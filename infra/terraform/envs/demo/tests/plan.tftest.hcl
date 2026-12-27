# An offline plan of the demo (#47). Both providers are mocked, so this needs no AWS
# account and costs nothing. It catches type errors, broken references and failed
# conditions, and checks the network rules below; it can't catch what only AWS rejects.

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
      arn        = "arn:aws:iam::123456789012:user/plan-test"
    }
  }

  mock_data "aws_availability_zones" {
    defaults = {
      names = ["us-east-1a", "us-east-1b"]
    }
  }

  mock_data "aws_elb_service_account" {
    defaults = {
      arn = "arn:aws:iam::127311923021:root"
    }
  }
}

mock_provider "random" {}

mock_provider "tls" {}

# The real provider knows each validation record's domain at plan time; a mock doesn't,
# and the records' for_each needs it.
override_resource {
  target          = module.alb.aws_acm_certificate.this
  override_during = plan
  values = {
    arn = "arn:aws:acm:us-east-1:123456789012:certificate/plan-test"
    domain_validation_options = [{
      domain_name           = "relay.example.com"
      resource_record_name  = "_check.relay.example.com."
      resource_record_type  = "CNAME"
      resource_record_value = "_check.acm-validations.aws."
    }]
  }
}

variables {
  domain_name     = "relay.example.com"
  route53_zone_id = "Z0000000000000000000"
  web_origins     = ["https://relay-demo.example.com"]
  alert_email     = "ops@example.com"
}

run "plan" {
  command = plan

  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.api_from_alb.from_port == 8000 &&
      aws_vpc_security_group_ingress_rule.api_from_alb.to_port == 8000
    )
    error_message = "The API accepts only its own port, from the load balancer."
  }

  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.mcp_from_api.from_port == 8001 &&
      aws_vpc_security_group_ingress_rule.mcp_from_api.to_port == 8001
    )
    error_message = "The MCP server accepts only its own port, from the API."
  }

  assert {
    condition     = alltrue([for rule in aws_vpc_security_group_egress_rule.to_db : rule.from_port == 5432 && rule.to_port == 5432])
    error_message = "The services reach the database on PostgreSQL's port only."
  }

  assert {
    condition     = alltrue([for rule in aws_vpc_security_group_egress_rule.https_out : rule.from_port == 443 && rule.to_port == 443])
    error_message = "The only traffic to the internet is HTTPS."
  }

  assert {
    condition     = aws_ecr_repository.app.image_tag_mutability == "IMMUTABLE"
    error_message = "A pushed image tag must never be overwritten."
  }

  assert {
    condition     = length(module.observability.alarm_names) == 4
    error_message = "The four alarms of design §13 must exist."
  }

  assert {
    condition = (
      contains(module.api.secret_names, "MCP_TOKEN_PRIVATE_KEY") &&
      !contains(module.mcp.secret_names, "MCP_TOKEN_PRIVATE_KEY") &&
      !contains(module.jobs.secret_names, "MCP_TOKEN_PRIVATE_KEY")
    )
    error_message = "Only the API task may hold the private token key (#155)."
  }
}

run "one_zone_is_refused" {
  command = plan

  variables {
    availability_zones = ["us-east-1a"]
  }

  expect_failures = [var.availability_zones]
}
