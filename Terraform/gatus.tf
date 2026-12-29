# ============================================================================
# Gatus Infrastructure Host Endpoints (Terraform -> CephFS -> K3s Gatus)
#
# Renders all Terraform-managed Proxmox VMs and LXCs (with monitor != false)
# into /mnt/sharedrive/Lab/gatus/infra-hosts.yaml. K3s mounts that CephFS
# directory read-only into Gatus at /config/infra so new hosts appear
# automatically on every `./tf.sh apply` with zero manual UI edits.
#
# Client devices (phone, RTX-Greed, x1-carbon) live outside Terraform and are
# intentionally excluded from the status portal.
# ============================================================================

locals {
  gatus_vms = [
    for k in sort(keys(var.vms)) : {
      name  = var.vms[k].name
      ip    = var.vms[k].ip
      alert = coalesce(var.vms[k].alert, true)
    }
    if coalesce(var.vms[k].monitor, true)
  ]

  gatus_lxcs = [
    for k in sort(keys(var.lxcs)) : {
      name  = var.lxcs[k].name
      ip    = var.lxcs[k].ip
      alert = coalesce(var.lxcs[k].alert, true)
    }
    if coalesce(var.lxcs[k].monitor, true)
  ]
}

resource "local_file" "gatus_infra_hosts" {
  filename        = "/mnt/sharedrive/Lab/gatus/infra-hosts.yaml"
  file_permission = "0644"

  content = templatefile("${path.module}/gatus-infra-hosts.yml.tftpl", {
    vms  = local.gatus_vms
    lxcs = local.gatus_lxcs
  })
}
