"""
Test settings.

Existing tests call the JSON API directly, without a browser, so CSRF checking is
switched off here. The CSRF tests in test_phase10_security.py turn it back on
explicitly with create_app(..., csrf_enabled=True).
"""
import os

os.environ["MULESHIELD_CSRF"] = "0"
os.environ.setdefault("MULESHIELD_AUTO_SEED", "0")
