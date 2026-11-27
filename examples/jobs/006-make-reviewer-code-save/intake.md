DECISION: ACCEPT
RISK: low
SURFACES: none
RESCOPED: no

## Summary
- Accepted as a small, low-risk change to one agent definition
- Filed by `health propose` for the pattern `reviewer-code/haiku no-result`
- Adds one rule to `.claude/agents/reviewer-code.md`: save the review first
- Leaves out the other reviewers and any change to `factory/bin/job`

## Scope
Add a rule to `.claude/agents/reviewer-code.md` telling the reviewer to save its review through `factory/bin/job review` before it writes its one-line reply.

## Why
Four of 21 Haiku code reviews ended with no saved review, so the job had no verdict to move on. The fix is one rule in one agent file.
