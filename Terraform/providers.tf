# 1Password provider is retained ONLY for the resource "onepassword_item"."_1pass_vm_entry"
# in main.tf (it creates/updates the per-VM login items). All *credential* data sources
# (proxmox_creds / unifi_creds / dead proxmox_ssh_creds) were removed in Phase 5C:
# Proxmox + UniFi service creds are now brokered through Vault KV (kv/homelab/hermes-*)
# and injected as TF_VAR_* by Terraform/tf.sh (dual-path: interactive OIDC or Hermes AppRole).
provider "onepassword" {
}

# --- Vault-brokered service credentials (set by tf.sh from Vault KV; never committed) ---
variable "proxmox_api_token" {
  description = "PVE API token (user@realm!tokenid=secret) for hermes@pve, from kv/homelab/hermes-proxmox"
  type        = string
  sensitive   = true
}

variable "unifi_username" {
  description = "UniFi admin username (hermes), from kv/homelab/hermes-unifi"
  type        = string
  sensitive   = true
}

variable "unifi_password" {
  description = "UniFi admin password (hermes), from kv/homelab/hermes-unifi"
  type        = string
  sensitive   = true
}

variable "unifi_api_url" {
  description = "UniFi controller base URL, from kv/homelab/hermes-unifi endpoint"
  type        = string
}

provider "proxmox" {
  # Endpoint is stable and non-secret; the bpg provider appends /api2/json itself,
  # so this stays the bare base URL (NOT the KV's .../api2/json API path).
  endpoint  = "https://knight.swage:8006/"
  api_token = var.proxmox_api_token
  insecure  = false

  # SSH is only used for snippet (cloud-init user-data) uploads; VM ops use the API.
  # The private key is supplied via PROXMOX_VE_SSH_PRIVATE_KEY by Terraform/tf.sh,
  # which reads it from 1Password ("Ansible" vault -> "Terraform Proxmox SSH").
  # No ssh-agent or on-disk key required. Run terraform through ./tf.sh.
  ssh {
    username = "root"
  }
}

provider "unifi" {
  username = var.unifi_username
  password = var.unifi_password
  api_url  = var.unifi_api_url

  allow_insecure = false
}