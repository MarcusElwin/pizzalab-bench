# Harbor export (not built yet)

PLAN.md M6 asks for a Harbor task export with a separate verifier environment
whose tests call the grader's `/grade` instead of local test files. This is not
implemented in v0.1-pre. The compose stack (`docker/compose.yaml`) already
provides the pieces it needs: the agent container reaches `sim:8080`, and the
verifier would run on `net-grade` and call `grader:9090/grade`.
