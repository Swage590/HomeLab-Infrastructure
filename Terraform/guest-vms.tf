# ============================================================================
# Isolated Friend / Guest VMs on Sandbox VLAN 99 (`10.59.99.0/24`, Zone: Dmz)
#
# Each entry in `var.guest_vms` provisions:
#   1. UniFi DHCP reservation + `*.swage` local DNS record on `Sandbox` (VLAN 99)
#   2. Cloud-init snippet with `localadmin` bootstrap only (no local swage/hermes)
#   3. Proxmox Ubuntu 26.04 VM attached to `vmbr0` with `vlan_id = 99` + HA
#   4. Warpgate GitOps `Role/guest-<owner>`, `Target/<name>` (scoped guest Vault
#      SSH CA role), and `Target/<name>-admin` (Swage admin Vault SSH CA role)
#      via `warpgate.tf` -> `/mnt/sharedrive/Lab/warpgate/targets.yaml`.
#
# Deliberately excluded from `gatus.tf` (`monitor = false`) and from all
# internal CephFS/SMB/Vault-Agent Ansible groups.
# ============================================================================

variable "guest_vms" {
  description = "Map of isolated friend VMs provisioned on Sandbox VLAN 99"
  type = map(object({
    name        = string
    owner       = string
    node_name   = optional(string, "barbarian")
    cpu         = optional(number, 2)
    memory      = optional(number, 4)
    disk_size   = optional(number, 40)
    mac         = string
    ip          = string
    ha          = optional(bool, true)
    vlan_id     = optional(number, 99)
    description = optional(string)
  }))
  default = {}
}

locals {
  guest_vm_datastores = {
    for k, g in var.guest_vms : k => g.ha ? var.default_vm_datastore_id : var.local_vm_datastore_id
  }

  guest_snippet_datastores = {
    for k, g in var.guest_vms : k => g.ha ? var.shared_snippets_datastore_id : "local"
  }
}

resource "unifi_user" "guest_client" {
  for_each = var.guest_vms

  mac              = each.value.mac
  name             = each.value.name
  fixed_ip         = each.value.ip
  network_id       = data.unifi_network.lan.id # UniFi "Sandbox" (VLAN 99)
  note             = "[Proxmox Guest VM] Sandbox VLAN ${each.value.vlan_id} (${each.value.owner})"
  local_dns_record = "${each.value.name}.${var.domain}"
}

resource "proxmox_virtual_environment_file" "guest_user_data" {
  for_each     = var.guest_vms
  content_type = "snippets"
  datastore_id = local.guest_snippet_datastores[each.key]
  node_name    = each.value.node_name

  source_raw {
    data = templatefile("${path.module}/user-data-guest.yml.tftpl", {
      hostname       = each.value.name
      fqdn           = "${each.value.name}.${var.domain}"
      swage_ssh_key  = local.swage_ssh_key
      hermes_ssh_key = local.hermes_ssh_key
    })
    file_name = "user-data-${each.key}.yml"
  }
}

resource "proxmox_virtual_environment_vm" "guest_vm" {
  for_each = var.guest_vms

  name        = each.value.name
  description = coalesce(each.value.description, "[Proxmox Guest VM] Isolated Sandbox ${each.value.vlan_id} VM for ${each.value.owner}")
  node_name   = each.value.node_name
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
    datastore_id = local.guest_vm_datastores[each.key]
    file_format  = "raw"
    type         = "4m"
  }

  tags = compact([
    "ubuntu",
    "guest-vm",
    "sandbox-${each.value.vlan_id}",
    each.value.ha ? "ha-enabled" : "pinned-host",
    "terraform-managed",
  ])

  disk {
    datastore_id = local.guest_vm_datastores[each.key]
    file_id      = proxmox_virtual_environment_download_file.ubuntu_cloud_image[each.value.node_name].id
    interface    = "scsi0"
    size         = each.value.disk_size
  }

  boot_order    = ["scsi0"]
  scsi_hardware = "virtio-scsi-pci"

  operating_system {
    type = "l26"
  }

  serial_device {}

  network_device {
    bridge      = "vmbr0"
    vlan_id     = each.value.vlan_id
    mac_address = upper(unifi_user.guest_client[each.key].mac)
  }

  initialization {
    datastore_id      = local.guest_vm_datastores[each.key]
    interface         = "scsi1"
    user_data_file_id = proxmox_virtual_environment_file.guest_user_data[each.key].id
    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }
  }

  lifecycle {
    ignore_changes = [
      node_name,
      disk[0].datastore_id,
      disk[0].file_id,
      disk[0].size,
      initialization[0].user_data_file_id,
      initialization[0].ip_config,
    ]
  }
}

resource "proxmox_virtual_environment_haresource" "guest_vm_ha" {
  for_each = {
    for k, g in var.guest_vms : k => g
    if g.ha
  }

  resource_id  = "vm:${proxmox_virtual_environment_vm.guest_vm[each.key].vm_id}"
  state        = "started"
  max_relocate = 3
  max_restart  = 3
}

output "guest_vm_ids" {
  description = "Map of isolated Sandbox 99 guest VM names to Proxmox VMIDs"
  value = {
    for k, vm in proxmox_virtual_environment_vm.guest_vm : k => vm.vm_id
  }
}
