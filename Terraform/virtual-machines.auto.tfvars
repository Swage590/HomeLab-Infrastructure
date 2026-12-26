vms = {
  Shadow-Knight    = { name = "Shadow-Knight", node_name = "knight", cpu = 2, memory = 8, mac = "02:00:00:0a:15:01", ip = "10.59.20.221" }
  Shadow-Warrior   = { name = "Shadow-Warrior", node_name = "warrior", cpu = 2, memory = 8, mac = "02:00:00:0a:15:02", ip = "10.59.20.222" }
  Shadow-Paladin   = { name = "Shadow-Paladin", node_name = "paladin", cpu = 2, memory = 8, mac = "02:00:00:0a:15:03", ip = "10.59.20.223" }
  Shadow-Barbarian = { name = "Shadow-Barbarian", node_name = "barbarian", cpu = 2, memory = 8, mac = "02:00:00:0a:15:04", ip = "10.59.20.224" }
  # Phase 3D: shrunk 8 -> 2 GB after MariaDB/PostgreSQL/nginx-lb migrated off
  # (mariadb.swage / postgres.swage / k3s-lb.swage). op-connect now runs
  # 1Password Connect only; disk untouched.
  op-connect = { name = "op-connect", node_name = "warrior", cpu = 2, memory = 2, mac = "02:00:00:0a:15:06", ip = "10.59.20.7" }
  Vault-1    = { name = "Vault-1", node_name = "knight", cpu = 2, memory = 4, mac = "02:00:00:0a:15:08", ip = "10.59.20.231", ha = false }
  Vault-2    = { name = "Vault-2", node_name = "warrior", cpu = 2, memory = 4, mac = "02:00:00:0a:15:09", ip = "10.59.20.232", ha = false }
  Vault-3    = { name = "Vault-3", node_name = "paladin", cpu = 2, memory = 4, mac = "02:00:00:0a:15:0a", ip = "10.59.20.233", ha = false }
  Hermes     = { name = "Hermes", node_name = "barbarian", cpu = 4, memory = 8, mac = "02:00:00:0a:15:0b", ip = "10.59.20.14" }

  # FreeIPA Phase 1: Rocky 10 HA identity VMs for the id.swages.net realm.
  # ha = true -> ceph-vm-pool disk + shared cephfs cloud-init snippet.
  # Negative anti-affinity (keep on distinct nodes) applied out-of-band post-apply.
  IPA-1 = { name = "IPA-1", node_name = "paladin", cpu = 2, memory = 4, mac = "02:00:00:0a:15:11", ip = "10.59.20.241", ha = true, os_family = "rocky", disk_size = 40, fqdn = "ipa-1.id.swages.net" }
  IPA-2 = { name = "IPA-2", node_name = "barbarian", cpu = 2, memory = 4, mac = "02:00:00:0a:15:12", ip = "10.59.20.242", ha = true, os_family = "rocky", disk_size = 40, fqdn = "ipa-2.id.swages.net" }
}
