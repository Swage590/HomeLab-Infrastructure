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