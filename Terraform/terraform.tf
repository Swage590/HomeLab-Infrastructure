terraform {
  backend "local" {
    path = "/mnt/sharedrive/Lab/terraform/terraform.tfstate"
  }
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.61.1"
    }
    onepassword = {
      source = "1Password/onepassword"
    }
    unifi = {
      source  = "ubiquiti-community/unifi"
      version = "0.41.3"
    }
    htpasswd = {
      source  = "loafoe/htpasswd"
      version = "~> 1.2"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.49"
    }
  }
}
