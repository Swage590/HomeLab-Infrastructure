lxcs = {
  obsidian-sync = {
    name      = "obsidian-sync"
    node_name = "warrior"
    cpu       = 1
    memory    = 512
    disk_size = 6
    mac       = "02:00:00:0a:15:0c"
    ip        = "10.59.20.12"
  }

  # Phase 1A base HA LXCs (Proxmox LXC Migration project)
  smtp = {
    name      = "smtp"
    node_name = "knight"
    cpu       = 1
    memory    = 512
    disk_size = 6
    mac       = "02:00:00:0a:15:10"
    ip        = "10.59.20.15"
  }

  k3s-lb = {
    name      = "k3s-lb"
    node_name = "warrior"
    cpu       = 1
    memory    = 512
    disk_size = 6
    mac       = "02:00:00:0a:15:0d"
    ip        = "10.59.20.10"
  }

  postgres = {
    name      = "postgres"
    node_name = "paladin"
    cpu       = 2
    memory    = 2048
    disk_size = 20
    mac       = "02:00:00:0a:15:0e"
    ip        = "10.59.20.11"
  }

  mariadb = {
    name      = "mariadb"
    node_name = "barbarian"
    cpu       = 2
    memory    = 2048
    disk_size = 20
    mac       = "02:00:00:0a:15:0f"
    ip        = "10.59.20.13"
  }

  # Phase 2A: Storehouse VM retired -> direct-swap HA LXC (same MAC/IP .20/:07); renamed storehouse -> smb (2027-01-01)
  smb = {
    name      = "smb"
    node_name = "barbarian"
    cpu       = 2
    memory    = 512
    disk_size = 4
    mac       = "02:00:00:0a:15:07"
    ip        = "10.59.20.20"
  }
}