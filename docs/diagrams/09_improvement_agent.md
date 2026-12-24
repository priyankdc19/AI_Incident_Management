# Phase 9: improvement agent (optional, planned)

Drawn from `docs/prompts/PHASE_09_IMPROVEMENT_AGENT.md` and `docs/SPEC.md` 9. Redrawn if Phase 9 is built.

```mermaid
flowchart TD
    BATCH["after an evaluation batch"] --> READ["read dev-split and live runs only<br/>(never validation or test labels)"]
    READ --> PAT["report failure patterns<br/>with counts and example traces"]
    PAT --> PROP["propose at most 3 changes:<br/>prompt versions, runbooks,<br/>tool descriptions, allowlisted settings"]
    PROP --> PROT{"touches a protected path?<br/>harness, approvals, remediation,<br/>fault controller, datasets, eval runner, CI"}
    PROT -- yes --> DROP["rejected by a CI check"]
    PROT -- no --> VAL{"beats the current version<br/>on validation, approval<br/>compliance still 100%?"}
    VAL -- no --> DROP2["dropped"]
    VAL -- yes --> PR["branch + pull request"]
    PR --> OWNER{"owner reviews"}
    OWNER -- merge --> MAIN["main"]
    OWNER -- close --> DROP3["closed"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class PROT,OWNER boundary
    class BATCH,READ,PAT,PROP,VAL,PR,DROP,DROP2,DROP3,MAIN planned
```

The agent never merges; only the owner does.
