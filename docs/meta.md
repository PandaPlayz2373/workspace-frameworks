# Meta add-on: Instagram Graph API

Off by default. `python3 /Users/tfs/directive-runner/execution/addon.py add meta`. Stdlib only.

```bash
python3 execution/setup_meta_auth.py --check                  # what's missing, days left on the token
python3 execution/setup_meta_auth.py --exchange <short-token> # make it long-lived (~60 days)
python3 execution/setup_meta_auth.py --discover               # find IG_USER_ID
python3 execution/tools/ig_posts.py --since 2026-11-01 --limit 20
```

Writes `META_ACCESS_TOKEN`, `META_TOKEN_EXPIRES` and `IG_USER_ID` into `.env`.

Trap: long-lived tokens last about 60 days. Everything works for two months, then every run fails at once.
`--check` prints the days remaining; re-run `--exchange` with a fresh short-lived token before it hits zero.
