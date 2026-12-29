# ============================================================================
# External Cloud Monitor — Lookout (GCP Always Free e2-micro in us-east1)
#
# Runs external Gatus (ext-status.swages.net) + K3s/Hermes dead-man's-switch
# heartbeats over a split-tunnel WireGuard link to UniFi (10.59.21.27).
# WireGuard private keys live in GCP Secret Manager (`lookout-wg-config`) and
# are fetched at boot via the VM's attached IAM service account — zero secrets
# in Terraform state or GCE instance metadata.
# ============================================================================

locals {
  lookout_name               = "lookout"
  lookout_wg_ip              = "10.59.21.7"
  lookout_fqdn               = "lookout.${lower(var.domain)}"
  lookout_wg_secret_id       = "lookout-wg-config"
  lookout_wg_dns_server      = "10.59.20.1"
  lookout_wg_routing_domains = ["~swage", "~id.swages.net"]
  lookout_wg_allowed_ips     = "10.59.20.0/24, 10.59.21.0/24"
  swages_net_cf_zone_id      = "090d7d992ca59ce1d89212e61349038f"
}

# --- Dedicated VPC (avoids GCP default VPC's 0.0.0.0/0 SSH/RDP/ICMP rules) ---
resource "google_compute_network" "lookout_vpc" {
  name                    = "lookout-vpc"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "lookout_us_east1" {
  name          = "lookout-us-east1"
  ip_cidr_range = "10.200.0.0/24"
  region        = var.gcp_region
  network       = google_compute_network.lookout_vpc.id
}

# Allow ONLY public HTTP/HTTPS for Caddy auto-TLS on ext-status.swages.net.
# SSH (22), Gatus internal API/heartbeats, and /health stay private over wg0.
resource "google_compute_firewall" "lookout_allow_web" {
  name    = "lookout-allow-web"
  network = google_compute_network.lookout_vpc.name

  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["lookout-web"]
}

# --- Least-Privilege Runtime IAM & Secret Manager Container ------------------
resource "google_service_account" "lookout_runtime" {
  account_id   = "lookout-runtime"
  display_name = "Lookout VM Runtime (Secret Manager Reader)"
}

resource "google_secret_manager_secret" "lookout_wg" {
  secret_id = local.lookout_wg_secret_id

  replication {
    user_managed {
      replicas {
        location = var.gcp_region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "lookout_wg_accessor" {
  secret_id = google_secret_manager_secret.lookout_wg.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.lookout_runtime.email}"
}

# --- 1Password Login Item (matches _1pass_vm_entry for Ansible sync-vars.py) -
resource "onepassword_item" "_1pass_lookout_entry" {
  vault    = "lqttkuu6qlvnzrcxpemr6w376i"
  category = "login"

  lifecycle {
    ignore_changes = [password]
  }

  title    = local.lookout_name
  username = "swage"

  password_recipe {
    length  = 40
    digits  = true
    symbols = false
  }
}

resource "random_password" "lookout_salt" {
  length  = 8
  special = false
}

resource "htpasswd_password" "lookout_password" {
  password = onepassword_item._1pass_lookout_entry.password
  salt     = random_password.lookout_salt.result
}

# --- GCP Always Free e2-micro Instance ---------------------------------------
resource "google_compute_instance" "lookout" {
  name         = local.lookout_name
  machine_type = "e2-micro"
  zone         = var.gcp_zone
  tags         = ["lookout-web"]

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 30
      type  = "pd-standard"
    }
  }

  network_interface {
    network    = google_compute_network.lookout_vpc.id
    subnetwork = google_compute_subnetwork.lookout_us_east1.id

    access_config {
      network_tier = "STANDARD"
    }
  }

  service_account {
    email  = google_service_account.lookout_runtime.email
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }

  metadata = {
    enable-oslogin = "FALSE"
    user-data = templatefile("${path.module}/user-data-lookout.yml.tftpl", {
      hostname           = local.lookout_name
      fqdn               = local.lookout_fqdn
      username           = "swage"
      password_hash      = htpasswd_password.lookout_password.sha512
      swage_ssh_key      = local.swage_ssh_key
      hermes_ssh_key     = local.hermes_ssh_key
      gcp_project_id     = var.gcp_project_id
      wg_secret_id       = google_secret_manager_secret.lookout_wg.secret_id
      wg_dns_server      = local.lookout_wg_dns_server
      wg_routing_domains = join(" ", [for d in local.lookout_wg_routing_domains : "'${d}'"])
      wg_allowed_ips     = local.lookout_wg_allowed_ips
    })
  }

  depends_on = [
    google_secret_manager_secret_iam_member.lookout_wg_accessor,
  ]

  lifecycle {
    ignore_changes = [
      boot_disk[0].initialize_params[0].image,
    ]
  }
}

# --- DNS: Internal (UniFi -> WireGuard IP) & Public (Cloudflare -> GCP IP) ---
resource "unifi_dns_record" "lookout" {
  name        = local.lookout_fqdn
  enabled     = true
  port        = 0
  record_type = "A"
  ttl         = 300
  value       = local.lookout_wg_ip
}

# Override UniFi's internal *.swages.net -> Traefik wildcard so LAN/VPN browsers
# reach ext-status.swages.net directly on GCP instead of hitting Traefik 404.
resource "unifi_dns_record" "ext_status_split_horizon" {
  name        = "ext-status.swages.net"
  enabled     = true
  port        = 0
  record_type = "A"
  ttl         = 300
  value       = google_compute_instance.lookout.network_interface[0].access_config[0].nat_ip
}

resource "cloudflare_record" "ext_status" {
  zone_id = local.swages_net_cf_zone_id
  name    = "ext-status"
  type    = "A"
  content = google_compute_instance.lookout.network_interface[0].access_config[0].nat_ip
  ttl     = 300
  proxied = false
  comment = "Managed by HomeLab-Infrastructure/Terraform (gcp-lookout.tf)"
}

output "lookout_public_ip" {
  description = "Public IPv4 of the GCP Lookout monitor (ext-status.swages.net)"
  value       = google_compute_instance.lookout.network_interface[0].access_config[0].nat_ip
}

output "lookout_wg_ip" {
  description = "Internal WireGuard IPv4 of the GCP Lookout monitor (lookout.swage)"
  value       = local.lookout_wg_ip
}
