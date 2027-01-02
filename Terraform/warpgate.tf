# ============================================================================
# Warpgate Declarative SSH Targets (Option B2: Terraform -> CephFS -> GitOps)
#
# Mirrors `gatus.tf`: renders all FreeIPA-enrolled Proxmox VMs, HA LXCs,
# static FreeIPA hosts (mage, witch, wizard, lookout), and isolated Sandbox 99
# friend VMs into `/mnt/sharedrive/Lab/warpgate/targets.yaml` using Warpgate's
# native `apiVersion: warpgate/v1` GitOps schema.
#
# Mounted read-only at `/etc/warpgate/gitops` in the k3s Warpgate pod:
#   - Zero Terraform -> Warpgate runtime API coupling
#   - Zero Warpgate Admin API token in Terraform
#   - All targets locked read-only (`managed`) in Warpgate UI (zero drift)
#   - 100% Vault SSH CA (`ssh-client-signer`) with scoped signing roles
# ============================================================================

variable "warpgate_static_hosts" {
  description = "FreeIPA-enrolled Linux hosts managed outside var.vms / var.lxcs"
  type = list(object({
    name        = string
    host        = string
    group       = string
    description = string
  }))
  default = [
    { name = "mage", host = "mage.swage", group = "workstations", description = "Bare-metal media + GPU worker (Ubuntu 26.04)" },
    { name = "witch", host = "witch.swage", group = "workstations", description = "Primary desktop jumpbox (Arch/Omarchy)" },
    { name = "wizard", host = "wizard.swage", group = "workstations", description = "Laptop jumpbox over WireGuard (Arch/Omarchy)" },
    { name = "lookout", host = "lookout.swage", group = "homelab-vms", description = "External GCP monitor over WireGuard (Ubuntu 24.04)" },
  ]
}

variable "warpgate_guest_vms" {
  description = "Isolated friend VMs on Sandbox VLAN 99 (split friend/admin Warpgate targets)"
  type = map(object({
    name        = string
    fqdn        = optional(string)
    owner       = string
    description = optional(string)
  }))
  default = {}
}

locals {
  warpgate_vms = [
    for k in sort(keys(var.vms)) : {
      name        = var.vms[k].name
      host        = coalesce(var.vms[k].fqdn, "${var.vms[k].name}.${var.domain}")
      description = "Proxmox VM (${var.vms[k].ip})"
    }
  ]

  warpgate_lxcs = [
    for k in sort(keys(var.lxcs)) : {
      name        = var.lxcs[k].name
      host        = "${var.lxcs[k].name}.${var.domain}"
      description = "Proxmox HA LXC (${var.lxcs[k].ip})"
    }
  ]

  warpgate_guests = concat(
    [
      for k in sort(keys(var.guest_vms)) : {
        name        = var.guest_vms[k].name
        host        = "${var.guest_vms[k].name}.${var.domain}"
        owner       = var.guest_vms[k].owner
        description = coalesce(var.guest_vms[k].description, "Isolated Sandbox ${var.guest_vms[k].vlan_id} VM (${var.guest_vms[k].owner})")
      }
    ],
    [
      for k in sort(keys(var.warpgate_guest_vms)) : {
        name        = var.warpgate_guest_vms[k].name
        host        = coalesce(var.warpgate_guest_vms[k].fqdn, "${var.warpgate_guest_vms[k].name}.${var.domain}")
        owner       = var.warpgate_guest_vms[k].owner
        description = coalesce(var.warpgate_guest_vms[k].description, "Isolated Sandbox 99 VM (${var.warpgate_guest_vms[k].owner})")
      }
    ],
  )

  warpgate_guest_owners = sort(distinct([for g in local.warpgate_guests : g.owner]))
}

resource "local_file" "warpgate_gitops_targets" {
  filename        = "/mnt/sharedrive/Lab/warpgate/targets.yaml"
  file_permission = "0644"

  content = templatefile("${path.module}/warpgate-targets.yml.tftpl", {
    vms          = local.warpgate_vms
    lxcs         = local.warpgate_lxcs
    static_hosts = var.warpgate_static_hosts
    guests       = local.warpgate_guests
    guest_owners = local.warpgate_guest_owners
  })
}
