# Ground profile reference inputs

[Ground profile](../../spec/CCSDS.md) tests only. Use a fresh scratch directory
outside the checkout. With Python 3 and lxml installed, prepare the inputs once
from [CSSM](https://github.com/CCSDS-CSSM/902Releases/releases/tag/SANA_Release-20260526)
and [SANA record 2](https://sanaregistry.org/r/mpsfileschemas/records/2).
Preserve original line endings.

```sh
git -c core.autocrlf=false clone --depth 1 --branch SANA_Release-20260526 https://github.com/CCSDS-CSSM/902Releases.git cssm
test "$(git -C cssm rev-parse HEAD)" = 56ed6a7825f7b7459ad1fa3544521995f12aaa00 || exit 1
curl -fsSLO https://sanaregistry.org/files/mpsfileschemas/MPSFileFormats-1.0.zip
echo '17d330647957c1532ab4e371d57e37cb8036767b5fe226ab1b7e31b040849c61  MPSFileFormats-1.0.zip' | sha256sum -c - || exit 1
python -m zipfile -e MPSFileFormats-1.0.zip mps
```

From the SCRAP root run `python schemas/ccsds/verify.py /path/to/scratch`
offline. [SHA256SUMS](SHA256SUMS) pins the complete XSD trees, including
CDE, trajectory, antenna and functional resource dependencies, MAL types
and the two DDOR examples. The check stages verified bytes only and ignores
instance schema hints. A missing or changed dependency fails the run.

The matching control edits an in-memory copy for the reference comparison
alone. No partner data is repaired. Only the two original sample documents
and the synthetic control undergo instance validation. Compiling MPS schemas
does not demonstrate file exchange or live service support.
