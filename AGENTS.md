# Odoo av_products module ("AV Library")

Odoo addon by Quincy Owen Solutions: AV product library with multi-vendor catalog, price-list imports, and a Portal-style quote builder. Version 1.11.0 (copied from the Grok Bot box, `av_products_work/v111`). Odoo Bot owns the deployed version; check with it before deploying anything.

## Stack
- Odoo addon (Python models, XML views, OWL/JS + SCSS in `static/src`). Depends on `product` and `sale`.
- Module code is in `av_products/`. Import scripts are in `av_products/scripts/`.

## Test
- No automated test folder in this copy. Bump `version` in `av_products/__manifest__.py` and add a migration in `av_products/migrations/` when models change.

## Rules
- Never put passwords, VPN keys, or NAS logins in code or commits.
- Ask before `git push` or deleting files. Keep changes small and run the tests after each change.
