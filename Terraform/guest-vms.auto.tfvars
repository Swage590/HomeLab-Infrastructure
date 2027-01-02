# Isolated friend/guest VMs on Sandbox VLAN 99 (10.59.99.0/24; static range .10-.99)
guest_vms = {
  friend2-vm = {
    name        = "friend2-vm"
    owner       = "friend2"
    node_name   = "barbarian"
    cpu         = 2
    memory      = 4
    disk_size   = 40
    mac         = "02:00:00:0a:63:02"
    ip          = "10.59.99.12"
    ha          = true
    description = "Pilot isolated Sandbox 99 VM for friend2"
  }
}
