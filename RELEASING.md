# Releasing meshbook-cli

PyPI is append-only: a version that is out cannot be replaced, only yanked.
meshbook-cli pins `meshbook-sdk` (`>=0.4.5,<0.5` since 0.14.2), so the order is
always **meshbook-sdk first, then this package** (and meshbook-mcp beside
it). Paths below are relative to this repo; `../meshbook-sdk` and
`../meshbook` are the SDK and server checkouts.

## 1. Before the version bump

1. The SDK release this one needs is published, or will be first (its own
   RELEASING.md). Until it is on PyPI, the `test` and `lowest` CI jobs cannot
   install; the `sdk-main` job tests against the SDK's main branch meanwhile.
2. One OpenAPI snapshot for the three clients (critique C-09): copy the SDK's
   `tests/contract/openapi.json` and `openapi.source.json` here, then

       python scripts/contract_check.py --spec tests/contract/openapi.json \
           --registry meshbook.endpoints --same-as ../meshbook-sdk/tests/contract/openapi.json

   To re-pin from the server yourself, pin what production runs (the deployed
   commit of the server's `main`), never a branch:

       python scripts/refresh_openapi.py --server ../meshbook --rev <deployed commit>

   `openapi.source.json` records the source relative to this repo; never an
   absolute path (it ships in the sdist).
3. Run everything CI runs, in a venv with the SDK the release needs:
   `ruff check .`, `python scripts/cli_contract.py`, the two contract checks,
   `pytest -ra`.

## 2. The release commit

1. `pyproject.toml` `version` is the only place the version is written
   (`mesh --version` reads it through meshbook-sdk's `running_version`).
2. Every `meshbook-sdk` requirement in `pyproject.toml` (runtime, `[agent]`,
   `[dev]`), `MIN_SDK`/`MAX_SDK` in `mesh/_preflight.py`, the README's
   dependency line and the `lowest` CI job's exact pin say the same range;
   `tests/test_0140.py` and `tests/test_0130.py` check it.
3. `CHANGELOG.md`: a dated entry with a **Rollback** line and a
   **Changed behaviour** section a script author can act on (output order,
   exit codes, removed keys, new prompts or required flags).

## 3. CI pins (critique C-30)

The workflow runs with `permissions: contents: read` and builds the
distribution once; the publish job uploads exactly the artefact the smoke
test installed. Actions are pinned by commit SHA, with the release tag in a comment
(since 01/12/2026); Dependabot proposes the updates as pull requests. When
changing a pin by hand, look the SHA up in the action's own repository (the
commit the release tag points to). Never write a SHA that was not looked up.
A major bump of upload-artifact or download-artifact must move both together,
and is only proven by a tag run, because pull-request CI never reaches the
publish job.

## 4. Tag and publish

    git tag v<version> && git push origin v<version>

CI runs the test matrix, the lowest-pin job, the build with the wheel smoke
test (the wheel installed into a clean venv must report the tag's version
from its metadata and refuse a call with no config with exit 2), refuses a
snapshot older than 45 days, then publishes the tested artefact through PyPI
trusted publishing.

## 5. Verify what PyPI serves

In a fresh venv:

    pip install "meshbook-cli==<version>"
    mesh --version
    python -c "import meshbook; print(meshbook.VERSION, meshbook.VERSION_SOURCE)"

`pip download "meshbook-cli==<version>" --no-deps` and compare its sha256
with the CI `dist` artefact.

## 6. Roll out to the benches

Per bench and per config directory (`MESHBOOK_CONFIG_DIR`):

* pip: `pip install -U "meshbook-cli==<version>"` (pulls the SDK floor).
  On Windows close every running `mesh` first (README, "Upgrading on
  Windows").
* editable checkout: `git pull` in both checkouts; the running versions come
  from each checkout's own `pyproject.toml`.

Then check the bench: `mesh doctor` must print both versions (with
`checkout` or `metadata` beside each), `agent lane: ok` on a key-holding
seat (never revoke a bearer on a bench that says `bearer fallback`), and the
mesh it acts in. One read in each mesh the bench uses.

Before rolling out a release with **Changed behaviour**, grep the family's
scripts for what changed (for 0.14.0: `items[0]` / `items[-1]` on chat
reads, `.members` on `members list --json`, exit-code branches on 1, and
`agent revoke` without `--yes`).

## 7. Rollback

* pip: `pip install "meshbook-cli==<previous>"` (each CHANGELOG entry names
  its own rollback pin and the SDK range it runs on).
* A bad release on PyPI is YANKED (`pip` then skips it unless pinned
  exactly), never deleted, and fixed by a new version.
