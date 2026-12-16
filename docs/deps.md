# How to Update the Crossbench Dependency

This guide provides a step-by-step process for updating the
`third_party/crossbench` dependency.

### Step 1: Roll the Crossbench Dependency

Use the `roll-dep` tool to update the revision of `crossbench` in the `DEPS`
file. Run the following command from the project's root directory:

```bash
roll-dep third_party/crossbench
```

This will create a new commit with the updated dependency.

### Step 2: Update vpython.toml Packages

The `vpython.toml` file in the project root is generated from
`third_party/crossbench/vpython.toml` (enforced by `PRESUBMIT.py`). Regenerate
it from the project root:

```bash
vpython3 tools/generate_vpython_spec.py
```

If `third_party/crossbench/vpython.toml` changed, this updates `vpython.toml`
and regenerates `vpython.toml.uv.lock`. Add any changed files to your commit:

```bash
git add vpython.toml vpython.toml.uv.lock
git commit --amend
```

### Step 3: Verify the Update

After `roll-dep` completes, run the presubmit checks to ensure that the new
version of `crossbench` doesn't introduce any breaking changes:

```bash
git cl presubmit
```

### Step 4: Fix Breaking Changes (If Necessary)

If the presubmit checks fail, you will need to fix the issues. Once you have
fixed the breaking changes, amend the commit created by `roll-dep` to include
your fixes. This keeps the dependency roll and the necessary fixes in a single,
atomic commit.

```bash
git commit --amend
```
