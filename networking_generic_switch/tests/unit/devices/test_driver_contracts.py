#
#  Licensed under the Apache License, Version 2.0 (the "License"); you may
#  not use this file except in compliance with the License. You may obtain
#  a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#  WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#  License for the specific language governing permissions and limitations
#  under the License.

"""Device driver interface contract tests.

Two layers of driver test coverage are provided here:

* Layer 0: every driver registered under the ``generic_switch.devices``
  entry point namespace is enumerated, so a newly registered driver is
  exercised without anyone writing tests for it.
* Layer 1: every driver method is checked to be callable with the
  parameters declared by :class:`GenericSwitchDevice`, so the basic
  shape of the interface matches across all drivers.

Vendor command correctness stays with the per-driver unit tests; these
tests only pin the shared interface.
"""

from importlib import metadata
import inspect
import unittest

from networking_generic_switch.devices import GENERIC_SWITCH_NAMESPACE
from networking_generic_switch.devices import GenericSwitchDevice


def _public_api():
    """Return the public API methods declared by the base device class."""
    return {
        name: func
        for name, func in inspect.getmembers(GenericSwitchDevice,
                                             inspect.isfunction)
        if not name.startswith('_')
    }


class TestDriverContracts(unittest.TestCase):

    def test_registered_drivers_import(self):
        failures = []
        for ep in sorted(metadata.entry_points(
                group=GENERIC_SWITCH_NAMESPACE),
                key=lambda ep: ep.name):
            try:
                ep.load()
            except Exception as exc:
                failures.append('%s: %r' % (ep.name, exc))
        self.assertEqual([], failures)

    def test_driver_methods_accept_base_call_convention(self):
        failures = []
        for ep in sorted(metadata.entry_points(
                group=GENERIC_SWITCH_NAMESPACE),
                key=lambda ep: ep.name):
            cls = ep.load()
            for name, base_func in sorted(_public_api().items()):
                # Mirror the mechanism driver: required parameters are
                # passed positionally (names may differ in overrides),
                # optional parameters by keyword.
                args = []
                kwargs = {}
                for param in (
                        inspect.signature(base_func).parameters.values()):
                    if param.name == 'self':
                        continue
                    if param.default is param.empty:
                        args.append(None)
                    else:
                        kwargs[param.name] = None
                try:
                    inspect.signature(
                        getattr(cls, name)).bind(None, *args, **kwargs)
                except TypeError as exc:
                    failures.append('%s.%s: %s' % (ep.name, name, exc))
        self.assertEqual([], failures)
