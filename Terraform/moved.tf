# In-place rename of VM "Tavern" -> "op-connect" (card t_3f8b090c).
# These moved blocks re-key all seven per-VM resources from the old map key to
# the new one WITHOUT destroying/recreating anything: VMID 106, IP 10.59.20.7,
# MAC 02:00:00:0a:15:06, disk, and 1Password Connect state are all preserved.
# The guest OS hostname rename and Vault AppRole cutover were performed live
# first (zero-downtime); this file only re-keys Terraform state.

moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Tavern"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["op-connect"]
}

moved {
  from = proxmox_virtual_environment_haresource.vm_ha["Tavern"]
  to   = proxmox_virtual_environment_haresource.vm_ha["op-connect"]
}

moved {
  from = proxmox_virtual_environment_file.user_data["Tavern"]
  to   = proxmox_virtual_environment_file.user_data["op-connect"]
}

moved {
  from = unifi_user.client["Tavern"]
  to   = unifi_user.client["op-connect"]
}

moved {
  from = onepassword_item._1pass_vm_entry["Tavern"]
  to   = onepassword_item._1pass_vm_entry["op-connect"]
}

moved {
  from = random_password.vm_salt["Tavern"]
  to   = random_password.vm_salt["op-connect"]
}

moved {
  from = htpasswd_password.vm_password["Tavern"]
  to   = htpasswd_password.vm_password["op-connect"]
}

# ============================================================================
# Domain-wide lowercase standardization (2026-12-30)
# Re-key all 10 capitalized VMs in-place with zero VM/1P/UniFi destruction.
# ============================================================================

# --- Shadow-Knight -> shadow-knight ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Shadow-Knight"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["shadow-knight"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Shadow-Knight"]
  to   = proxmox_virtual_environment_file.user_data["shadow-knight"]
}
moved {
  from = unifi_user.client["Shadow-Knight"]
  to   = unifi_user.client["shadow-knight"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Shadow-Knight"]
  to   = onepassword_item._1pass_vm_entry["shadow-knight"]
}
moved {
  from = random_password.vm_salt["Shadow-Knight"]
  to   = random_password.vm_salt["shadow-knight"]
}
moved {
  from = htpasswd_password.vm_password["Shadow-Knight"]
  to   = htpasswd_password.vm_password["shadow-knight"]
}

# --- Shadow-Warrior -> shadow-warrior ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Shadow-Warrior"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["shadow-warrior"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Shadow-Warrior"]
  to   = proxmox_virtual_environment_file.user_data["shadow-warrior"]
}
moved {
  from = unifi_user.client["Shadow-Warrior"]
  to   = unifi_user.client["shadow-warrior"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Shadow-Warrior"]
  to   = onepassword_item._1pass_vm_entry["shadow-warrior"]
}
moved {
  from = random_password.vm_salt["Shadow-Warrior"]
  to   = random_password.vm_salt["shadow-warrior"]
}
moved {
  from = htpasswd_password.vm_password["Shadow-Warrior"]
  to   = htpasswd_password.vm_password["shadow-warrior"]
}

# --- Shadow-Paladin -> shadow-paladin ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Shadow-Paladin"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["shadow-paladin"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Shadow-Paladin"]
  to   = proxmox_virtual_environment_file.user_data["shadow-paladin"]
}
moved {
  from = unifi_user.client["Shadow-Paladin"]
  to   = unifi_user.client["shadow-paladin"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Shadow-Paladin"]
  to   = onepassword_item._1pass_vm_entry["shadow-paladin"]
}
moved {
  from = random_password.vm_salt["Shadow-Paladin"]
  to   = random_password.vm_salt["shadow-paladin"]
}
moved {
  from = htpasswd_password.vm_password["Shadow-Paladin"]
  to   = htpasswd_password.vm_password["shadow-paladin"]
}

# --- Shadow-Barbarian -> shadow-barbarian ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Shadow-Barbarian"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["shadow-barbarian"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Shadow-Barbarian"]
  to   = proxmox_virtual_environment_file.user_data["shadow-barbarian"]
}
moved {
  from = unifi_user.client["Shadow-Barbarian"]
  to   = unifi_user.client["shadow-barbarian"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Shadow-Barbarian"]
  to   = onepassword_item._1pass_vm_entry["shadow-barbarian"]
}
moved {
  from = random_password.vm_salt["Shadow-Barbarian"]
  to   = random_password.vm_salt["shadow-barbarian"]
}
moved {
  from = htpasswd_password.vm_password["Shadow-Barbarian"]
  to   = htpasswd_password.vm_password["shadow-barbarian"]
}

# --- Vault-1 -> vault-1 ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Vault-1"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["vault-1"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Vault-1"]
  to   = proxmox_virtual_environment_file.user_data["vault-1"]
}
moved {
  from = unifi_user.client["Vault-1"]
  to   = unifi_user.client["vault-1"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Vault-1"]
  to   = onepassword_item._1pass_vm_entry["vault-1"]
}
moved {
  from = random_password.vm_salt["Vault-1"]
  to   = random_password.vm_salt["vault-1"]
}
moved {
  from = htpasswd_password.vm_password["Vault-1"]
  to   = htpasswd_password.vm_password["vault-1"]
}

# --- Vault-2 -> vault-2 ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Vault-2"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["vault-2"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Vault-2"]
  to   = proxmox_virtual_environment_file.user_data["vault-2"]
}
moved {
  from = unifi_user.client["Vault-2"]
  to   = unifi_user.client["vault-2"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Vault-2"]
  to   = onepassword_item._1pass_vm_entry["vault-2"]
}
moved {
  from = random_password.vm_salt["Vault-2"]
  to   = random_password.vm_salt["vault-2"]
}
moved {
  from = htpasswd_password.vm_password["Vault-2"]
  to   = htpasswd_password.vm_password["vault-2"]
}

# --- Vault-3 -> vault-3 ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Vault-3"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["vault-3"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Vault-3"]
  to   = proxmox_virtual_environment_file.user_data["vault-3"]
}
moved {
  from = unifi_user.client["Vault-3"]
  to   = unifi_user.client["vault-3"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Vault-3"]
  to   = onepassword_item._1pass_vm_entry["vault-3"]
}
moved {
  from = random_password.vm_salt["Vault-3"]
  to   = random_password.vm_salt["vault-3"]
}
moved {
  from = htpasswd_password.vm_password["Vault-3"]
  to   = htpasswd_password.vm_password["vault-3"]
}

# --- Hermes -> hermes ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["Hermes"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["hermes"]
}
moved {
  from = proxmox_virtual_environment_haresource.vm_ha["Hermes"]
  to   = proxmox_virtual_environment_haresource.vm_ha["hermes"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["Hermes"]
  to   = proxmox_virtual_environment_file.user_data["hermes"]
}
moved {
  from = unifi_user.client["Hermes"]
  to   = unifi_user.client["hermes"]
}
moved {
  from = onepassword_item._1pass_vm_entry["Hermes"]
  to   = onepassword_item._1pass_vm_entry["hermes"]
}
moved {
  from = random_password.vm_salt["Hermes"]
  to   = random_password.vm_salt["hermes"]
}
moved {
  from = htpasswd_password.vm_password["Hermes"]
  to   = htpasswd_password.vm_password["hermes"]
}

# --- IPA-1 -> ipa-1 ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["IPA-1"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["ipa-1"]
}
moved {
  from = proxmox_virtual_environment_haresource.vm_ha["IPA-1"]
  to   = proxmox_virtual_environment_haresource.vm_ha["ipa-1"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["IPA-1"]
  to   = proxmox_virtual_environment_file.user_data["ipa-1"]
}
moved {
  from = unifi_user.client["IPA-1"]
  to   = unifi_user.client["ipa-1"]
}
moved {
  from = onepassword_item._1pass_vm_entry["IPA-1"]
  to   = onepassword_item._1pass_vm_entry["ipa-1"]
}
moved {
  from = random_password.vm_salt["IPA-1"]
  to   = random_password.vm_salt["ipa-1"]
}
moved {
  from = htpasswd_password.vm_password["IPA-1"]
  to   = htpasswd_password.vm_password["ipa-1"]
}

# --- IPA-2 -> ipa-2 ---
moved {
  from = proxmox_virtual_environment_vm.ubuntu_vm["IPA-2"]
  to   = proxmox_virtual_environment_vm.ubuntu_vm["ipa-2"]
}
moved {
  from = proxmox_virtual_environment_haresource.vm_ha["IPA-2"]
  to   = proxmox_virtual_environment_haresource.vm_ha["ipa-2"]
}
moved {
  from = proxmox_virtual_environment_file.user_data["IPA-2"]
  to   = proxmox_virtual_environment_file.user_data["ipa-2"]
}
moved {
  from = unifi_user.client["IPA-2"]
  to   = unifi_user.client["ipa-2"]
}
moved {
  from = onepassword_item._1pass_vm_entry["IPA-2"]
  to   = onepassword_item._1pass_vm_entry["ipa-2"]
}
moved {
  from = random_password.vm_salt["IPA-2"]
  to   = random_password.vm_salt["ipa-2"]
}
moved {
  from = htpasswd_password.vm_password["IPA-2"]
  to   = htpasswd_password.vm_password["ipa-2"]
}

# ============================================================================
# Functional service naming: storehouse -> smb LXC (2027-01-01)
# Re-key the HA LXC in-place with zero CT/mp0/idmap/1P/UniFi destruction.
# ============================================================================
moved {
  from = proxmox_virtual_environment_container.ubuntu_lxc["storehouse"]
  to   = proxmox_virtual_environment_container.ubuntu_lxc["smb"]
}
moved {
  from = proxmox_virtual_environment_haresource.lxc_ha["storehouse"]
  to   = proxmox_virtual_environment_haresource.lxc_ha["smb"]
}
moved {
  from = unifi_user.lxc_client["storehouse"]
  to   = unifi_user.lxc_client["smb"]
}
moved {
  from = onepassword_item._1pass_lxc_entry["storehouse"]
  to   = onepassword_item._1pass_lxc_entry["smb"]
}
