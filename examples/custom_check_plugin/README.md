# A custom check for tickcheck

This small package adds the check `my_custom_check`, which finds trades that are too large. Copy
the folder to start your own.

```
uv pip install -e examples/custom_check_plugin
tickcheck explain my_custom_check
```

After that, a config can name it like any other check:

```yaml
kind: trades
checks:
  my_custom_check:
    params:
      max_size: 50000
```

## How it works

- `my_custom_check.py` has the check. It has its rule twice, once for each engine, and both must
  find exactly the same rows.
- `pyproject.toml` has an entry in the group `tickcheck.checks`. The entry has the name of the check
  and points to its class. That is all tickcheck needs to find it.
- `test_my_custom_check.py` runs it on both engines. That needs pytest and DuckDB, which the extra
  `test` installs:

```
uv pip install -e 'examples/custom_check_plugin[test]'
pytest examples/custom_check_plugin
```

A check that compares a row with earlier ones says in `lookback` which ones it needs. Data that
arrives in chunks relies on that. The docstrings in `tickcheck/checks/base.py` describe each part.

If the check can't be loaded, `tickcheck explain my_custom_check` says why. Other checks keep
working.
