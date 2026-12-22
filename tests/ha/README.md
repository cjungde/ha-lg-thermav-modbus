# Migration tests

`test_migration.py` loads this integration and `lg_heatpump` side by side on an
in-memory Modbus unit. The plain `pytest` run skips it.

To run it, copy into an empty directory: `custom_components/`, `tests/` and
`pyproject.toml` from a checkout of `lg-heatpump/lg_heatpump`, then
`custom_components/lg_thermav_r290/` and `test_migration.py` (into `tests/`)
from here. In that directory, with `lg_heatpump`'s test requirements installed:

```bash
python -m pytest tests/test_migration.py
```
