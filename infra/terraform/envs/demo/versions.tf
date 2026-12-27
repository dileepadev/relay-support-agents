terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
  }
  # State in the bootstrap bucket, with S3's native lock file. The bucket and key come from
  # backend.hcl: `terraform init -backend-config=backend.hcl` (see backend.hcl.example).
  backend "s3" {}
}
