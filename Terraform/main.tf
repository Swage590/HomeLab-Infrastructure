variable "vms" {
  type = map(object({
    name         = string
    node_name    = optional(string)
    node         = optional(string)
    cpu          = number
    memory       = number
    mac          = string
    ip           = string
    ha           = optional(bool)
    datastore_id = optional(string)
    datastore    = optional(string)
    os_family    = optional(string) # "ubuntu" (default) or "rocky"
    disk_size    = optional(number) # GiB; default 100
    fqdn         = optional(string) # default "${name}.${domain}"
    monitor      = optional(bool)   # Gatus status portal; default true
    alert        = optional(bool)   # Gatus Discord alerting; default true
  }))
}

variable "cloud_image_url" {
  description = "URL of the cloud image to download and use for VMs"
  type        = string
  default     = "https://cloud-images.ubuntu.com/resolute/current/resolute-server-cloudimg-amd64.img"
}

variable "cloud_image_file_name" {
  description = "The file name for the downloaded cloud image in the datastore"
  type        = string
  default     = "resolute-server-cloudimg-amd64.img"
}

variable "cloud_image_datastore_id" {
  description = "Datastore where the base cloud image is stored"
  type        = string
  default     = "local"
}

variable "rocky_cloud_image_url" {
  description = "URL of the Rocky Linux GenericCloud qcow2 image for Rocky-family VMs"
  type        = string
  default     = "https://dl.rockylinux.org/pub/rocky/10/images/x86_64/Rocky-10-GenericCloud-Base.latest.x86_64.qcow2"
}

variable "rocky_cloud_image_file_name" {
  description = "The file name for the downloaded Rocky cloud image in the datastore. Must end in .iso or .img: PVE's download-url API rejects other extensions for content_type=iso (ISO_EXT_RE_0 = /\\.(?:iso|img)/i). The file content stays qcow2 — PVE imports it as a VM disk regardless of extension, same as the Ubuntu .img cloud image."
  type        = string
  default     = "Rocky-10-GenericCloud-Base.latest.x86_64.img"
}

variable "domain" {
  description = "TLD of your env"
  type        = string
  default     = "Swage"
}

# --- Storage Defaults ---
variable "default_vm_datastore_id" {
  description = "Shared Ceph pool for HA VM disks and EFI"
  type        = string
  default     = "ceph-vm-pool"
}

variable "local_vm_datastore_id" {
  description = "Host-local storage for pinned VMs"
  type        = string
  default     = "local-lvm"
}

variable "shared_snippets_datastore_id" {
  description = "Cluster-wide shared datastore (CephFS/NFS) for HA cloud-init snippets"
  type        = string
  default     = "cephfs" # Adjust to match your shared snippets-capable storage
}

locals {
  # Flag HA vs Local: explicit flag if defined, otherwise infer from "Shadow-" prefix
  is_ha = {
    for k, vm in var.vms : k => coalesce(
      vm.ha,
      !startswith(coalesce(vm.name, k), "Shadow-")
    )
  }

  # Datastore for VM OS disk and EFI disk
  vm_datastores = {
    for k, vm in var.vms : k => coalesce(
      vm.datastore_id,
      vm.datastore,
      local.is_ha[k] ? var.default_vm_datastore_id : var.local_vm_datastore_id
    )
  }

  # Datastore for cloud-init snippets (Local storage for Shadow VMs, Shared for HA)
  snippet_datastores = {
    for k, vm in var.vms : k => local.is_ha[k] ? var.shared_snippets_datastore_id : "local"
  }

  # Initial host placement
  vm_nodes = {
    for k, vm in var.vms : k => coalesce(vm.node_name, vm.node, "knight")
  }

  unique_nodes = toset(values(local.vm_nodes))

  # OS family per VM (default "ubuntu"); drives cloud image, cloud-init template, and tags
  vm_os_family = {
    for k, vm in var.vms : k => coalesce(vm.os_family, "ubuntu")
  }

  # FQDN per VM (default "<name>.<domain>"); Rocky VMs override to id.swages.net
  vm_fqdn = {
    for k, vm in var.vms : k => coalesce(vm.fqdn, "${vm.name}.${var.domain}")
  }

  # Disk size per VM in GiB (default 100)
  vm_disk_size = {
    for k, vm in var.vms : k => coalesce(vm.disk_size, 100)
  }

  # Nodes hosting at least one Rocky-family VM (target for the Rocky image download)
  rocky_nodes = toset([
    for k, vm in var.vms : local.vm_nodes[k] if coalesce(vm.os_family, "ubuntu") == "rocky"
  ])
}

# Base OS image cached on each target host's local datastore
resource "proxmox_virtual_environment_download_file" "ubuntu_cloud_image" {
  for_each = local.unique_nodes

  content_type        = "iso"
  datastore_id        = var.cloud_image_datastore_id
  node_name           = each.key
  url                 = var.cloud_image_url
  file_name           = var.cloud_image_file_name
  overwrite           = false
  overwrite_unmanaged = true
  upload_timeout      = 1800
}

# Rocky Linux cloud image cached on each host running a Rocky-family VM (FreeIPA Phase 1)
resource "proxmox_virtual_environment_download_file" "rocky_cloud_image" {
  for_each = local.rocky_nodes

  content_type        = "iso"
  datastore_id        = var.cloud_image_datastore_id
  node_name           = each.key
  url                 = var.rocky_cloud_image_url
  file_name           = var.rocky_cloud_image_file_name
  overwrite           = false
  overwrite_unmanaged = true
  upload_timeout      = 1800
}

data "unifi_network" "lan" {
  name = "Sandbox"
}

resource "unifi_user" "client" {
  for_each = var.vms

  mac              = each.value.mac
  name             = each.value.name
  fixed_ip         = each.value.ip
  network_id       = data.unifi_network.lan.id
  note             = "[Proxmox] Created by Terraform"
  local_dns_record = "${each.value.name}.${var.domain}"
}

# Floating Keepalived VIP DNS record for the 3-node HashiCorp Vault Raft cluster
resource "unifi_dns_record" "vault_vip" {
  name        = "vault.${lower(var.domain)}"
  enabled     = true
  port        = 0
  record_type = "A"
  ttl         = 300
  value       = "10.59.20.230"
}

# Internal DNS record for 1Password Connect running on op-connect (outside k3s)
resource "unifi_dns_record" "onepassword_connect" {
  name        = "connect.${lower(var.domain)}"
  enabled     = true
  port        = 0
  record_type = "A"
  ttl         = 300
  value       = var.vms["op-connect"].ip
}

# Cloud-Init Snippet
resource "proxmox_virtual_environment_file" "user_data" {
  for_each     = var.vms
  content_type = "snippets"
  datastore_id = local.snippet_datastores[each.key]
  node_name    = local.vm_nodes[each.key]

  source_raw {
    data = local.vm_os_family[each.key] == "rocky" ? templatefile("${path.module}/user-data-rocky.yml.tftpl", {
      hostname       = each.value.name
      fqdn           = local.vm_fqdn[each.key]
      password_hash  = htpasswd_password.vm_password[each.key].sha512
      swage_ssh_key  = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHNVigjWD/3m7VN4DxPG8nadvsq6eBb/NBNH0iomRVih"
      hermes_ssh_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIGW9L0S/GrsTdTSWoC5z2//WdU+80ndmZj1bG8yvPET hermes@Hermes.Swage"
      }) : templatefile("${path.module}/user-data.yml.tftpl", {
      hostname       = each.value.name
      username       = "swage"
      password_hash  = htpasswd_password.vm_password[each.key].sha512
      fqdn           = local.vm_fqdn[each.key]
      ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHNVigjWD/3m7VN4DxPG8nadvsq6eBb/NBNH0iomRVih"
    })
    file_name = "user-data-${each.key}.yml"
  }
}

# Virtual Machines
resource "proxmox_virtual_environment_vm" "ubuntu_vm" {
  for_each = var.vms

  name        = each.value.name
  description = local.is_ha[each.key] ? "[Proxmox HA] Managed by Terraform" : "[Proxmox Pinned] Managed by Terraform"
  node_name   = local.vm_nodes[each.key]
  bios        = "ovmf"

  agent {
    enabled = true
    timeout = "10s"
  }

  started = true

  cpu {
    cores = each.value.cpu
    type  = "host"
  }

  memory {
    dedicated = each.value.memory * 1024
  }

  efi_disk {
    datastore_id = local.vm_datastores[each.key]
    file_format  = "raw"
    type         = "4m"
  }

  tags = local.is_ha[each.key] ? [
    local.vm_os_family[each.key],
    "ha-enabled",
    "terraform-managed",
    ] : [
    local.vm_os_family[each.key],
    "pinned-host",
    "terraform-managed",
  ]

  disk {
    datastore_id = local.vm_datastores[each.key]
    file_id      = local.vm_os_family[each.key] == "rocky" ? proxmox_virtual_environment_download_file.rocky_cloud_image[local.vm_nodes[each.key]].id : proxmox_virtual_environment_download_file.ubuntu_cloud_image[local.vm_nodes[each.key]].id
    interface    = "scsi0"
    size         = local.vm_disk_size[each.key]
  }

  boot_order    = ["scsi0"]
  scsi_hardware = "virtio-scsi-pci"

  operating_system {
    type = "l26"
  }

  serial_device {}

  network_device {
    bridge      = "vmbr0"
    mac_address = upper(unifi_user.client[each.key].mac)
  }

  initialization {
    datastore_id      = local.vm_datastores[each.key]
    interface         = "scsi1"
    user_data_file_id = proxmox_virtual_environment_file.user_data[each.key].id
    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }
  }

  lifecycle {
    ignore_changes = [
      node_name, # Essential for HA so Proxmox migration doesn't trigger Terraform drift
      disk[0].datastore_id,
      disk[0].file_id,
      disk[0].size,
      initialization[0].user_data_file_id,
      initialization[0].ip_config,
    ]

    # NOTE: no replace_triggered_by on the cloud-init snippet — editing a
    # user-data snippet must never destroy/replace a running VM.
  }
}

resource "proxmox_virtual_environment_haresource" "vm_ha" {
  for_each = {
    for k, vm in var.vms : k => vm
    if local.is_ha[k]
  }

  resource_id  = "vm:${proxmox_virtual_environment_vm.ubuntu_vm[each.key].vm_id}"
  state        = "started"
  max_relocate = 3
  max_restart  = 3
}

# ---------------------------------------------------------------------------
# FreeIPA Phase 1 — Proxmox HA anti-affinity (IPA-1 / IPA-2)
#
# bpg/proxmox 0.61.1 registers IPA-1/IPA-2 with the cluster HA manager via
# proxmox_virtual_environment_haresource.vm_ha above, but it has NO resource
# for HA *rules*. PVE 9.x manages anti-affinity through `ha-manager rules`
# (REST API: /cluster/ha/rules). The negative anti-affinity rule keeping IPA-1
# and IPA-2 on distinct nodes is therefore applied OUT-OF-BAND during the
# live-apply phase, once both VMIDs exist:
#
#   ha-manager rules add resource-affinity freeipa-anti-affinity \
#     --affinity negative \
#     --resources vm:<IPA-1-vmid>,vm:<IPA-2-vmid>
#
# (REST equivalent: POST /cluster/ha/rules with type=resource-affinity,
#  rule_id=freeipa-anti-affinity, affinity=negative,
#  resources="vm:<IPA-1-vmid>,vm:<IPA-2-vmid>")
#
# NOTE: verify exact flag/param names against the live PVE 9.3.1 cluster
# (`ha-manager rules --help` / `pvesh get /cluster/ha/rules`) at apply time;
# resolve <IPA-1-vmid>/<IPA-2-vmid> from terraform state or the PVE GUI.
# ---------------------------------------------------------------------------

resource "onepassword_item" "_1pass_vm_entry" {
  for_each = var.vms

  vault    = "lqttkuu6qlvnzrcxpemr6w376i"
  category = "login"

  lifecycle {
    ignore_changes = [password]
  }

  title      = each.value.name
  note_value = "[Proxmox] Created by Terraform"
  url        = "${each.value.name}.${var.domain}"

  username = local.vm_os_family[each.key] == "rocky" ? "localadmin" : "swage"
  password_recipe {
    length  = 50
    symbols = false
  }

  section {
    label = "Networking"

    field {
      label = "MAC Address"
      type  = "STRING"
      value = each.value.mac
    }

    field {
      label = "IP Address"
      type  = "URL"
      value = each.value.ip
    }
  }
}

resource "random_password" "vm_salt" {
  for_each = var.vms
  length   = 8
  special  = false
}

resource "htpasswd_password" "vm_password" {
  for_each = var.vms

  password = onepassword_item._1pass_vm_entry[each.key].password
  salt     = random_password.vm_salt[each.key].result
}

# ============================================================================
# Proxmox HA LXC Containers (Phase 1 LXC Foundation)
# ============================================================================

variable "lxcs" {
  description = "Map of Proxmox LXC containers managed by Terraform"
  type = map(object({
    name         = string
    node_name    = optional(string)
    cpu          = number
    memory       = number # MiB
    swap         = optional(number)
    disk_size    = optional(number) # GiB
    mac          = string
    ip           = string
    ha           = optional(bool)
    unprivileged = optional(bool)
    nesting      = optional(bool)
    datastore_id = optional(string)
    monitor      = optional(bool) # Gatus status portal; default true
    alert        = optional(bool) # Gatus Discord alerting; default true
  }))
  default = {}
}

variable "lxc_template_url" {
  description = "Ubuntu LXC template URL downloaded once to shared CephFS"
  type        = string
  default     = "http://download.proxmox.com/images/system/ubuntu-26.04-standard_26.04-1_amd64.tar.zst"
}

variable "lxc_template_file_name" {
  description = "Filename of the Ubuntu LXC template stored on shared CephFS"
  type        = string
  default     = "ubuntu-26.04-standard_26.04-1_amd64.tar.zst"
}

variable "lxc_template_datastore_id" {
  description = "Cluster-shared datastore storing LXC templates (vztmpl)"
  type        = string
  default     = "cephfs"
}

locals {
  lxc_is_ha = {
    for k, ct in var.lxcs : k => coalesce(ct.ha, true)
  }

  lxc_datastores = {
    for k, ct in var.lxcs : k => coalesce(
      ct.datastore_id,
      local.lxc_is_ha[k] ? var.default_vm_datastore_id : var.local_vm_datastore_id
    )
  }

  lxc_nodes = {
    for k, ct in var.lxcs : k => coalesce(ct.node_name, "knight")
  }
}

# Shared Ubuntu LXC template stored once on CephFS (accessible to all Proxmox nodes)
resource "proxmox_virtual_environment_download_file" "ubuntu_lxc_template" {
  count = length(var.lxcs) > 0 ? 1 : 0

  content_type        = "vztmpl"
  datastore_id        = var.lxc_template_datastore_id
  node_name           = "knight"
  url                 = var.lxc_template_url
  file_name           = var.lxc_template_file_name
  overwrite           = false
  overwrite_unmanaged = true
  upload_timeout      = 1800
}

resource "unifi_user" "lxc_client" {
  for_each = var.lxcs

  mac              = each.value.mac
  name             = each.value.name
  fixed_ip         = each.value.ip
  network_id       = data.unifi_network.lan.id
  note             = "[Proxmox LXC] Created by Terraform"
  local_dns_record = "${each.value.name}.${var.domain}"
}

resource "onepassword_item" "_1pass_lxc_entry" {
  for_each = var.lxcs

  vault    = "lqttkuu6qlvnzrcxpemr6w376i"
  category = "login"

  lifecycle {
    ignore_changes = [password]
  }

  title      = each.value.name
  note_value = "[Proxmox LXC] Created by Terraform"
  url        = "${each.value.name}.${var.domain}"

  username = "swage"
  password_recipe {
    length  = 50
    symbols = false
  }

  section {
    label = "Networking"

    field {
      label = "MAC Address"
      type  = "STRING"
      value = each.value.mac
    }

    field {
      label = "IP Address"
      type  = "URL"
      value = each.value.ip
    }
  }
}

resource "proxmox_virtual_environment_container" "ubuntu_lxc" {
  for_each = var.lxcs

  description   = local.lxc_is_ha[each.key] ? "[Proxmox HA LXC] Managed by Terraform" : "[Proxmox Pinned LXC] Managed by Terraform"
  node_name     = local.lxc_nodes[each.key]
  unprivileged  = coalesce(each.value.unprivileged, true)
  start_on_boot = true
  started       = true

  tags = local.lxc_is_ha[each.key] ? [
    "ubuntu",
    "lxc",
    "ha-enabled",
    "terraform-managed",
    ] : [
    "ubuntu",
    "lxc",
    "pinned-host",
    "terraform-managed",
  ]

  operating_system {
    template_file_id = proxmox_virtual_environment_download_file.ubuntu_lxc_template[0].id
    type             = "ubuntu"
  }

  cpu {
    cores = each.value.cpu
  }

  memory {
    dedicated = each.value.memory
    swap      = coalesce(each.value.swap, 512)
  }

  disk {
    datastore_id = local.lxc_datastores[each.key]
    size         = coalesce(each.value.disk_size, 4)
  }

  features {
    nesting = coalesce(each.value.nesting, true)
  }

  network_interface {
    name        = "eth0"
    bridge      = "vmbr0"
    mac_address = upper(unifi_user.lxc_client[each.key].mac)
  }

  initialization {
    hostname = each.value.name

    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }

    user_account {
      keys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHNVigjWD/3m7VN4DxPG8nadvsq6eBb/NBNH0iomRVih",                     # Swage
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIGW9L0S/GrsTdTSWoC5z2//WdU+80ndmZj1bG8yvPET hermes@Hermes.Swage", # Hermes headless automation (root bootstrap + Vault-cert access)
      ]
      password = onepassword_item._1pass_lxc_entry[each.key].password
    }
  }

  lifecycle {
    ignore_changes = [
      node_name,   # Essential for HA so Proxmox migration doesn't trigger Terraform drift
      mount_point, # Host CephFS bind-mounts (mp0) are attached on Proxmox hosts (root@pam only)
      operating_system[0].template_file_id,
      # Bootstrap keys/password are applied once at CT creation; ignoring drift
      # so existing LXCs (obsidian-sync) are never modified or replaced when
      # the key list evolves. New LXCs still receive both keys on first boot.
      initialization[0].user_account,
    ]
  }
}

resource "proxmox_virtual_environment_haresource" "lxc_ha" {
  for_each = {
    for k, ct in var.lxcs : k => ct
    if local.lxc_is_ha[k]
  }

  resource_id  = "ct:${proxmox_virtual_environment_container.ubuntu_lxc[each.key].vm_id}"
  state        = "started"
  max_relocate = 3
  max_restart  = 3
}

output "lxc_vm_ids" {
  description = "Map of Terraform-managed LXC names to Proxmox CTIDs"
  value = {
    for k, ct in proxmox_virtual_environment_container.ubuntu_lxc : k => ct.vm_id
  }
}
