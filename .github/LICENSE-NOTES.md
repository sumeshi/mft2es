# Release license collection

The collector includes installed runtime license/NOTICE files and the build
Python's license. Development-only dependencies are excluded.

## mft 0.11.0

The [tagged Python project metadata](https://github.com/omerbenamram/pymft-rs/blob/68c379722956a34e18b5805414f5d32c304e036a/pyproject.toml)
declares the MIT license. The [published wheels](https://pypi.org/project/mft/0.11.0/#files)
also declare MIT in their metadata. The tagged source, source distribution
and wheels omit a license file and copyright notice (checked 2026-12-12).

`LICENSES/mft-0.11.0.txt` supplies the standard MIT text and author attribution
from [Cargo.toml](https://github.com/omerbenamram/pymft-rs/blob/68c379722956a34e18b5805414f5d32c304e036a/Cargo.toml).
The copyright line retains the template placeholders because the upstream
project only identifies the author.

The collector uses this material only for mft 0.11.0 when the installed
package has no license files. Installed license files take precedence. Other
missing licenses still produce an error. Embedded native dependencies are not
fully audited by this collector.
