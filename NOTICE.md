# Notice

This repository is a fork of
[kongo09/philips-airpurifier-coap](https://github.com/kongo09/philips-airpurifier-coap),
which builds on [Denaun/philips-airpurifier-coap](https://github.com/Denaun/philips-airpurifier-coap)
and [betaboon/philips-airpurifier-coap](https://github.com/betaboon/philips-airpurifier-coap).

## Upstream licensing

None of the upstream repositories contains a license file. The upstream `pyproject.toml`
declares `license = "MIT"` (added by the upstream maintainer in March 2026), and this fork is
distributed under that MIT declaration. The upstream code remains copyright of its respective
authors and contributors. A request to add an explicit license file upstream is pending.

## Third-party code

The icon loading code is MIT licensed by Thomas Lovén, see
[`custom_components/philips_airpurifier_local/LICENSE.txt`](custom_components/philips_airpurifier_local/LICENSE.txt).

The CoAP client and the encryption
([`coap_client.py`](custom_components/philips_airpurifier_local/coap_client.py) and
[`encryption.py`](custom_components/philips_airpurifier_local/encryption.py)) are adapted from
[aioairctrl](https://github.com/kongo09/aioairctrl), MIT licensed, copyright betaboon and
kongo09. The license text is in the same `LICENSE.txt`.

## Changes in this fork

Changes made in this fork are MIT licensed, see [LICENSE](LICENSE).
