# MedGuard AI

Group D · DBU MSITM 6341

MedGuard AI is a local, synthetic healthcare access demo. A branch clinician records an encounter and places a blood test order, a separate lab client retrieves an assigned order, and an internal reviewer sees enforcement decisions and active holds.

## Quick start

Use Python 3.12. Run these from the folder containing this README.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export MEDGUARD_SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export MEDGUARD_FIELD_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export MEDGUARD_VENDOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m medguard init
python -m medguard sessions
python -m medguard serve
```

On Windows PowerShell, use `.\.venv\Scripts\Activate.ps1` to activate. Set variables with `$env:MEDGUARD_SESSION_SECRET = (python -c 'import secrets; print(secrets.token_urlsafe(32))')` and the same pattern for the other two variables. Keep those values in the demo terminals. Use the same vendor key in the server setup and lab-client terminal.

Open [the local workspace](http://127.0.0.1:5000/). Copy a session code from the `sessions` output and sign in. Codes expire after one hour. Running `sessions` again revokes the previous batch. The default seed includes 1,000 generated patients. To use an existing Synthea CSV, run `python -m medguard init --synthea-csv /path/to/patients.csv` against a fresh database using `--db` before the subcommand, or set `MEDGUARD_DB` consistently in every terminal.

## Demo sequence

1. **New-hire impersonation.** Open an assigned record using the normal new-hire code. Sign out and repeat with the suspicious seeded session code. Opening the same record produces a hold and withholds the record. Sign in as the reviewer and open the case to see the derived network and device signals. Closing a session case revokes that session.
2. **Lab burst.** Use a fresh database or a cleared vendor hold with the previous request window expired. In a separate terminal with the same vendor key, run:

   ```bash
   python lab_client.py demo-order-01 demo-order-02 demo-order-03 demo-order-04 demo-order-05 demo-order-06
   ```

   The first five eligible requests return only order and specimen fields. The sixth is withheld and the Review Queue shows one hold. The internal case explains the counts. For a clinician-created order, use the Workspace to record an encounter, create a CBC order, and mark the specimen collected. Pass its order reference to the same client.
3. **Authorized wildcard report.** Sign in as the reporter. In a second terminal run `python -m medguard occupy-report-slot --seconds 30`. Run the report during the hold and verify that it is deferred. Retry after the slot is released and page through the authorized branch roster. The report connection is time-bounded and uses a separate SQLite lock file for cross-worker admission.
4. **Audit explanation.** As reviewer, open a decision and click **Explain decision**. The default uses the recorded reason. For a local LLM explanation, start Ollama with an installed model and set `MEDGUARD_OLLAMA_MODEL` to that model name before starting Flask. The integration uses Ollama's [generate endpoint](https://docs.ollama.com/api/generate) on loopback and sends only derived audit facts.

## Team split

| Owner | Files to own in GitHub |
|---|---|
| Christopher | `medguard/schema.sql`, `db.py`, `policy.py`, `service.py`, `report.py`, `references.py`, `lab_client.py` |
| Siyuan | `medguard/seed.py`, `risk.py`, synthetic event-generation and masking-evaluation improvements |
| Zhan | `medguard/web.py`, `explain.py`, `templates/`, `static/` |
| Shared | `medguard/__main__.py`, `tests/`, `.github/workflows/ci.yml`, `docs/design.md`, README and dependencies |

Upload the extracted contents into one private GitHub repository. Preserve the directory structure, including `.github/`. Once the initial project is in `main`, each owner can branch and open a pull request. Review paths that change shared contracts together.

## Verification and prototype limits

- `python -m pytest -q` runs the local workflow suite. `python -m medguard evaluate` prints held-out synthetic-model metrics.
- Isolation Forest trains on generated feature fixtures. This is a starting baseline for Siyuan's timestamped event generator and evaluation work. Internal scoring uses recent observations plus synthetic device and network flags. Vendor holds use deterministic thresholds; the vendor model score is recorded as evidence.
- The app uses synthetic, pre-issued session codes on localhost. Network/device values are seeded. The prototype does not integrate a live identity provider.
- Protected views and lab responses have explicit field projections. Stable external patient reference mapping is implemented and tested as an app-scoped helper. The lab endpoint remains order-scoped. The course proposal's identifier recall study still needs a labeled corpus and published evaluation.
- The review hold is supported in the MVP. General-purpose manager approvals and lab result submission remain stretch. The optional actual Ollama call requires a locally installed model.
