# Isolated friend/guest VMs on Sandbox VLAN 99 (10.59.99.0/24; static range .10-.99)
guest_vms = {
  ashe-vm = {
    name        = "ashe-vm"
    owner       = "ashe"
    node_name   = "barbarian"
    cpu         = 2
    memory      = 4
    disk_size   = 40
    mac         = "02:00:00:0a:63:01"
    ip          = "10.59.99.11"
    ha          = true
    description = "Isolated Sandbox 99 VM for Ashe"
  }
}
