# Tool Policy 1.0.0

- The Harness must work without MCP, Skills, network access, or an LLM API.
- Model uses no tool-provided business facts by default. Spec tools may clarify standards but cannot create business facts.
- Design may consult versioned architecture, database, security, middleware, component, SDK, and existing-interface documentation.
- Implementation may use code search, SDK documentation, build, test, and lint tools. Verification may additionally use static analysis and security checks.
- MCP output is ADVISORY by default. Future classifications are DETERMINISTIC_READ, ADVISORY_READ, REVERSIBLE_WRITE, and HIGH_RISK_WRITE.
- A Skill or MCP is never the authority for business or design truth. Prefer narrow, auditable assistance over broad “best practice” skills.

