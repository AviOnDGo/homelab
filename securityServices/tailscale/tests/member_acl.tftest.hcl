mock_provider "google" {}
mock_provider "tailscale" {}

variables {
  project_id                    = "test-project"
  credentials_file              = "terraform.tfvars.example"
  tailscale_oauth_client_id     = "test-client"
  tailscale_oauth_client_secret = "<mock-secret>"
  tailscale_tailnet             = "example.com"
  tailscale_admin_email         = "admin@example.com"
  tailscale_privileged_emails   = ["privileged@example.com"]
  tailscale_member_emails       = ["first@example.com", "second@example.com"]
}

run "admin_and_privileged_can_use_exit_nodes" {
  command = plan

  assert {
    condition = (
      length(jsondecode(nonsensitive(tailscale_acl.main.acl)).grants) == 1 &&
      jsondecode(nonsensitive(tailscale_acl.main.acl)).grants[0].src == [
        "group:admin",
        "group:privileged",
      ] &&
      jsondecode(nonsensitive(tailscale_acl.main.acl)).grants[0].dst == ["autogroup:internet"] &&
      jsondecode(nonsensitive(tailscale_acl.main.acl)).grants[0].ip == ["*"]
    )
    error_message = "Admin and privileged groups must share one exit-node grant."
  }
}

run "members_receive_dns_access" {
  command = plan

  assert {
    condition = (
      length(jsondecode(nonsensitive(tailscale_acl.main.acl)).groups["group:member"]) == 2 &&
      contains(jsondecode(nonsensitive(tailscale_acl.main.acl)).groups["group:member"], "first@example.com") &&
      contains(jsondecode(nonsensitive(tailscale_acl.main.acl)).groups["group:member"], "second@example.com")
    )
    error_message = "The ACL must include all configured member identities."
  }

  assert {
    condition = (
      length([
        for rule in jsondecode(nonsensitive(tailscale_acl.main.acl)).acls : rule
        if contains(rule.users, "group:member")
      ]) == 1 &&
      alltrue([
        for rule in jsondecode(nonsensitive(tailscale_acl.main.acl)).acls :
        rule.action == "accept" && length(rule.ports) == 1 && contains(rule.ports, "tag:server:53")
        if contains(rule.users, "group:member")
      ])
    )
    error_message = "The member group must retain its DNS-only server access."
  }
}

run "empty_member_list" {
  command = plan

  variables {
    tailscale_member_emails = []
  }

  assert {
    condition     = length(jsondecode(nonsensitive(tailscale_acl.main.acl)).groups["group:member"]) == 0
    error_message = "An empty member list must produce an empty ACL group."
  }
}
