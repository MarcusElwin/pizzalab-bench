# CI workflow

`github-workflow-ci.yml` is the CI workflow for this repo (rust, python and
sandbox jobs). The GitHub App that opened this PR is not allowed to write to
`.github/workflows/`, so it lives here. To enable it:

    mkdir -p .github/workflows && git mv ci/github-workflow-ci.yml .github/workflows/ci.yml
