---
name: 🌱 Feature Request
about: Suggest a feature or an agent improvement for this project
title: "🌱 Feature: Enter a short description of the issue"
labels: "type: feature, enhancement"
assignees: "dileepadev"
---

## 🌱 Feature Request

### 📜 Description

<!-- [REQUIRED] Briefly describe the feature and the problem or opportunity it addresses. -->

### 🧩 Component

<!-- [REQUIRED] Tick the parts of Relay Support Agents this affects. -->

- [ ] Store policy / policy engine
- [ ] Domain / data / seed
- [ ] MCP server / tools
- [ ] Agents (router, support, actions, escalation)
- [ ] Handoffs / guards
- [ ] Approvals
- [ ] Customer chat
- [ ] Approvals console / ops dashboard
- [ ] Evaluation / red-team
- [ ] API
- [ ] Observability / operations
- [ ] Infrastructure
- [ ] Other

### 📋 Scope

<!-- [REQUIRED] List the work to do, as a checklist. -->

<!-- example:
- [ ] Customers can ask for a replacement instead of a refund for a damaged item
- [ ] The request goes to the Escalation agent with the order and item IDs
-->

### ✅ Acceptance Criteria

<!-- [REQUIRED] List how we'll know it's done, as a checklist. -->

<!-- example:
- [ ] 2 new damaged-item scenarios pass on dev
- [ ] No new T7 (unnecessary escalation) failures
-->

### 📊 How Will We Measure It?

<!-- [REQUIRED for agent, tool or policy changes] Which metric should move, and by how much? Which scenarios or attack categories cover it? Is this a new ablation (E#)? -->

<!-- example:
- Hypothesis: fewer unnecessary escalations (T7) on damaged-item scenarios
- Scenarios: 2 new damaged-item scenarios; 1 new attack case
- Watch: pass^4, critical attack success, cost per resolved conversation
-->

### 🙋 Human Task

<!-- [OPTIONAL] Work in this issue that is never delegated to a coding agent (AGENTS.md), e.g. scenario labels, thresholds, interpreting metrics. Remove if not needed. -->

### 🔒 Security-Sensitive Paths

<!-- [OPTIONAL] Paths this touches that are listed in .github/CODEOWNERS and need a line-by-line human review, e.g. `src/relay_support_agents/domain/policy.py`. Remove if not needed. -->

### 🔗 Related Issues or PRs

<!-- [OPTIONAL] Link to any related issues or pull requests, e.g. "Part of #20". Remove if not needed. -->

### 📚 References

<!-- [OPTIONAL] Design sections, ADRs or docs this builds on, e.g. `docs/design.md` §8.5. Remove if not needed. -->

### 📝 Additional Information

<!-- [OPTIONAL] Any additional context about the feature request here. Remove if not needed. -->
