---
status: proposed
date: 2026-12-27
---

# ES256 for the agents' tool tokens

## Context and problem statement

The agent API mints a short-lived token per agent, and the MCP server derives the customer, the conversation and the scopes from it (ADR 002). The tokens were HS256, so the MCP server, which only needs to check them, held the same key the API signs with: whoever took over the MCP server could sign a token for any customer, conversation and scope. It was residual risk 3 in the threat model, accepted for v1.0 and tracked in the backlog (#61). Which signing scheme keeps the MCP server from minting tokens?

## Considered options

- Keep HS256 with one shared key
- ES256 (ECDSA on P-256): the API holds the private key, the MCP server only the public key
- EdDSA (Ed25519) with the same split
- RS256 (RSA) with the same split

## Decision outcome

Chosen option: "ES256", because it removes the MCP server's ability to mint tokens with no new dependency: PyJWT's `crypto` extra and `cryptography` are already installed, Node and the Terraform `tls` provider both generate P-256 keys, and ES256 is the most widely supported asymmetric JWT algorithm. EdDSA would work too, but ES256 is the more widely supported JWT algorithm (RFC 7518 marks it Recommended+; EdDSA came later, in RFC 8037). RSA keys and signatures are several times larger for no gain here.

### Consequences

- Good, because a compromised MCP server can no longer mint a token for another customer, conversation or scope; it keeps only what its own database role allows.
- Good, because the verifier accepts ES256 only, so HS256 with the public key as the secret (the classic key-confusion forgery), `none` and every other algorithm are refused, and tests cover each.
- Good, because the public key is not a secret: the MCP task gets it as a plain setting, and only the API task can read the private key from Secrets Manager.
- Bad, because there are two settings instead of one (`MCP_TOKEN_PRIVATE_KEY`, `MCP_TOKEN_PUBLIC_KEY`); `make token-keys` prints a new pair for `.env`, and tests, evals, the load test and the end-to-end test make their own.
- Bad, because it costs a little more than HMAC: on the development laptop, about 0.06 ms to sign and 0.1 ms to verify a token (HS256: 0.03 ms to sign), negligible next to a model call.
- Neutral: the customer's session token (`API_SESSION_KEY`) stays HS256, because the API both mints and checks it.

## More information

Issue #155; design §8.3; [threat model](../threat-model.md), residual risk 3; `src/relay_support_agents/mcp_server/keys.py` and `auth.py`.
