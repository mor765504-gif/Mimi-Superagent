# Canonical pixel Wanzi asset migration

The seven 96×96 pixel state PNGs are reused byte-for-byte from the native iOS asset catalog at `dd3bd7cac2d17585d154b78084712c6051122b10`. The manifest records source paths, Git blob IDs, SHA-256 hashes, dimensions and byte counts.

Former 3D and role-costume PNG contents are retired. Legacy role/body/default filenames are compatibility aliases for the idle pixel image, not independent artwork. Product logos remain separate. Historical screenshots and earlier Git revisions remain historical evidence.

Verify the manifest and aliases with `python frontend/tools/mimi-assets.py`; `--sync` refreshes aliases from approved pixels. This is a source-asset migration, not a completed application or physical-device acceptance.
