# mft2es

[![MIT License](http://img.shields.io/badge/license-MIT-blue.svg?style=flat)](LICENSE)
[![PyPI Version](https://img.shields.io/pypi/v/mft2es)](https://pypi.org/project/mft2es/)

![mft2es logo](https://gist.githubusercontent.com/sumeshi/c2f430d352ae763273faadf9616a29e5/raw/681a72cc27829497283409e19a78808c1297c2db/mft2es.svg)

A command-line tool and Python library for parsing Windows Master File Table (`$MFT`) and importing the results into Elasticsearch.

**mft2es** leverages the Rust-based parser [pymft-rs](https://github.com/omerbenamram/pymft-rs), making it faster than pure-Python parsers in many cases.


## Usage

**mft2es** can be used as a standalone command-line tool or integrated directly into your Python scripts.

```bash
$ mft2es '/path/to/your/$MFT'
```

```python
from mft2es import mft2es

mft2es("/path/to/your/$MFT")
```


### Arguments

**mft2es** can process multiple files at once:

```bash
$ mft2es 'file1/$MFT' 'file2/$MFT' 'file3/$MFT'
```

mft2es can recursively process all `MFT` and `$MFT` files under a specified directory:

```bash
$ tree .
mftfiles/
  ├── $MFT
  └── subdirectory/
    ├── $MFT
    └── subsubdirectory/
      └── $MFT

$ mft2es /mftfiles/ # The path is recursively expanded to all MFT and $MFT files.
```


### Options

```
--version, -v

--help, -h

--quiet, -q
  Suppress standard output
  (default: False)

--multiprocess, -m:
  Request multiprocessing even for small inputs (up to four workers).

--no-multiprocess:
  Disable worker processes, including automatic selection (same as -j 1).
  Cannot be combined with -m or a worker count above one.

--workers N, -j N:
  Set the maximum number of worker processes. Use 1 for serial processing.
  This takes precedence over -m and requires a positive integer.

--size:
  Number of records to process per chunk (default: 500)

--host:
  Elasticsearch host address (default: localhost)

--port:
  Elasticsearch port number (default: 9200)

--index:
  Destination index name (default: mft2es)

--scheme:
  Protocol scheme to use (http or https) (default: http)

--pipeline:
  Elasticsearch ingest pipeline to use (default: )

--timeline, --no-timeline:
  Generate MACB timeline records (default: True).
  Use --no-timeline for Standard records.

--tags:
  Comma-separated tags to add to each record
  (e.g., hostname, domain name) (default: )

--login:
  Username for Elasticsearch authentication

--pwd:
  Password for Elasticsearch authentication

--no-verify-certs:
  Disable TLS certificate verification (default: False)

--ca-certs:
  Path to a CA certificate bundle for TLS verification (default: None)
```

### Examples

When using from the command line:

```bash
$ mft2es '/path/to/your/$MFT' --host=localhost --port=9200 --index=foobar --size=500
```

When using from a Python script:

```python
mft2es("/path/to/your/$MFT", host="localhost", port=9200, index="foobar", chunk_size=500)
```

Input and extraction errors are reported to stderr while remaining inputs are
processed. Partial extraction exits 1, even with `--quiet`; output and
Elasticsearch errors stop processing.

With Elasticsearch authentication:

```bash
$ mft2es '/path/to/your/$MFT' --host=localhost --port=9200 --index=foobar --login=elastic --pwd=******
```

With timeline analysis mode:

```bash
$ mft2es '/path/to/your/$MFT' --timeline --index=mft-timeline
```

With tags for host identification:

```bash
$ mft2es '/path/to/your/$MFT' --tags "WORKSTATION-1,DOMAIN-ABC" --index=host-analysis
```

TLS verification is enabled by default. For a private CA, use
`--ca-certs /path/to/ca.pem` on the command line or
`ca_certs="/path/to/ca.pem"` in Python.

If a Bulk response rejects individual documents with status 429, only those
documents are retried, after 1, 2 and 4 seconds. A permanent error or exhausted
retries stop the import before the next chunk is sent, even within one input
batch. Documents already indexed remain in Elasticsearch.

### Choosing worker processes

`mft2json` automatically uses up to four workers for
a timeline export of an MFT file of at least 8 MiB at the default chunk size (500).
Smaller inputs, standard mode and custom chunk sizes run serially by default.
This applies to JSON, JSONL and NDJSON. The Python API keeps its existing
`multiprocess=False` default.

```bash
mft2json '$MFT' -o events.json
mft2json '$MFT' --no-multiprocess -o serial.json
mft2json '$MFT' -j 4 -o parallel.json
```

`mft2es` uses serial parsing by default. Pass `-m` or `-j N` to parallelize
parsing while keeping Elasticsearch requests in order. The worker count
is capped by available CPUs and platform limits. Larger pools may increase
memory use.

The automatic thresholds are performance heuristics. Use `--no-multiprocess`
or `-j 1` to bypass them when the environment cannot start worker processes.
These options control Python workers only. Native parsers may use threads.

Parallel results stay in input order. If a worker exits
unexpectedly, the command fails and preserves any previous JSON output.


## Appendix

### mft2json

**mft2es** also includes `mft2json`, a command-line tool for converting Windows Master File Table records into JSON files. :sushi: :sushi: :sushi:

```bash
$ mft2json '/path/to/your/$MFT' -o /path/to/output/target.json
```

Use `--format jsonl` (or `ndjson`) to write one record per line.
The default output extension is `.jsonl`:

```bash
$ mft2json '/path/to/your/$MFT' --format jsonl
```

With tags for host identification:

```bash
$ mft2json '/path/to/your/$MFT' --tags "WORKSTATION-1,DOMAIN-ABC" -o /path/to/output/target.json
```

You can also convert `$MFT` records directly into a Python `list[dict]`:

```python
from mft2es import mft2json

result: list[dict] = mft2json("/path/to/your/$MFT")
```


The first record sets the byte stride for the entire MFT. An invalid size,
a conflicting record boundary or a size inconsistent with the update sequence
array (USA) count stops extraction before any output is replaced. Incomplete
USA coverage in a later record and missing extension records cause partial
extraction. Other readable records are preserved. A mismatched fixup marker
alone does not discard a record.

### Timeline Analysis

mft2es creates MACB (Modified, Accessed, Changed, Birth) timeline records by default.

```bash
$ mft2es '/path/to/your/$MFT' --timeline --index=mft-timeline
```


### Upgrading from mft 0.7 to 0.11

The parser now preserves 100 ns timestamp precision and uses Windows path
separators on every platform. Unresolved paths can start with `[Orphaned]`.
Standard mode also reports corrected logical and physical file sizes and
structured values for attributes such as `SecurityDescriptor`.

Both modes now include the resolved input path in `log.file.path`. Identical
entries from two different input paths get different Elasticsearch document
IDs. Keep the input path and tags stable for repeat imports. When updating
an existing collection, use a fresh index to avoid duplicate events and
mapping conflicts with older output.

## Output Format Examples

### Standard Mode

Attributes are grouped by type in arrays, including singletons.
The top-level `path` is the representative path inside NTFS. Each FileName
attribute retains its own name and parent reference. For input paths with
undecodable bytes, Standard mode preserves the original bytes as hex in
`log.file.path_bytes_hex`.
Update readers and Elasticsearch queries from `attributes.FileName.data.path`
to `path` (`path.keyword` for exact matches with the default mapping).

```json
[
  {
    "header": {
      "signature": [
        70,
        73,
        76,
        69
      ],
      "usa_offset": 48,
      "usa_size": 3,
      "metadata_transaction_journal": 77648146,
      "sequence": 1,
      "hard_link_count": 1,
      "first_attribute_record_offset": 56,
      "flags": "ALLOCATED",
      "used_entry_size": 424,
      "total_entry_size": 1024,
      "base_reference": {
        "entry": 0,
        "sequence": 0
      },
      "first_attribute_id": 6,
      "record_number": 0
    },
    "valid_fixup": true,
    "path": "$MFT",
    "log": {
      "file": {
        "path": "/path/to/your/MFT"
      }
    },
    "attributes": {
      "StandardInformation": [{
        "header": {
          "type_code": "StandardInformation",
          "record_length": 96,
          "form_code": 0,
          "residential_header": {
            "data_size": 72,
            "index_flag": 0,
            "padding": 0
          },
          "name_size": 0,
          "name_offset": null,
          "data_flags": "(empty)",
          "instance": 0,
          "name": "",
          "start_offset": 56
        },
        "data": {
          "created": "2007-06-30T12:50:52.2523952Z",
          "modified": "2007-06-30T12:50:52.2523952Z",
          "mft_modified": "2007-06-30T12:50:52.2523952Z",
          "accessed": "2007-06-30T12:50:52.2523952Z",
          "file_flags": "FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM",
          "max_version": 0,
          "version": 0,
          "class_id": 0,
          "owner_id": 0,
          "security_id": 256,
          "quota": 0,
          "usn": 0
        }
      }],
      "FileName": [{
        "header": {
          "type_code": "FileName",
          "record_length": 104,
          "form_code": 0,
          "residential_header": {
            "data_size": 74,
            "index_flag": 1,
            "padding": 0
          },
          "name_size": 0,
          "name_offset": null,
          "data_flags": "(empty)",
          "instance": 3,
          "name": "",
          "start_offset": 152
        },
        "data": {
          "parent": {
            "entry": 5,
            "sequence": 5
          },
          "created": "2007-06-30T12:50:52.2523952Z",
          "modified": "2007-06-30T12:50:52.2523952Z",
          "mft_modified": "2007-06-30T12:50:52.2523952Z",
          "accessed": "2007-06-30T12:50:52.2523952Z",
          "logical_size": 16384,
          "physical_size": 16384,
          "flags": "FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM",
          "reparse_value": 0,
          "name_length": 4,
          "namespace": "Win32AndDos",
          "name": "$MFT"
        }
      }],
      "DATA": [{
        "header": {
          "type_code": "DATA",
          "record_length": 88,
          "form_code": 1,
          "residential_header": {
            "vnc_first": 0,
            "vnc_last": "0x198f",
            "unit_compression_size": 0,
            "allocated_length": 13402112,
            "file_size": 13402112,
            "valid_data_length": 13402112,
            "total_allocated": null
          },
          "name_size": 0,
          "name_offset": null,
          "data_flags": "(empty)",
          "instance": 1,
          "name": "",
          "start_offset": 256
        },
        "data": {
          "data_runs": [
            {
              "lcn_offset": 205374,
              "lcn_length": 4536,
              "run_type": "Standard"
            },
            {
              "lcn_offset": 261023,
              "lcn_length": 1288,
              "run_type": "Standard"
            },
            {
              "lcn_offset": 230736,
              "lcn_length": 336,
              "run_type": "Standard"
            },
            {
              "lcn_offset": 399772,
              "lcn_length": 384,
              "run_type": "Standard"
            }
          ]
        }
      }],
      "BITMAP": [{
        "header": {
          "type_code": "BITMAP",
          "record_length": 72,
          "form_code": 1,
          "residential_header": {
            "vnc_first": 0,
            "vnc_last": 0,
            "unit_compression_size": 0,
            "allocated_length": 2048,
            "file_size": 1640,
            "valid_data_length": 1640,
            "total_allocated": null
          },
          "name_size": 0,
          "name_offset": null,
          "data_flags": "(empty)",
          "instance": 5,
          "name": "",
          "start_offset": 344
        },
        "data": {
          "data_runs": [
            {
              "lcn_offset": 205373,
              "lcn_length": 1,
              "run_type": "Standard"
            }
          ]
        }
      }]
    },
    "tags": ["mft", "WORKSTATION-1", "DOMAIN-ABC"]
  }
]
```

### Timeline Mode

Timeline `event.type`: M → `modify`, A → `access`, C → `change`, B → `creation`.

```json
[
  {
    "@timestamp": "2007-06-30T12:50:52.2523952Z",
    "event": {
      "action": "mft-standardinformation-m",
      "category": [
        "file"
      ],
      "type": [
        "modify"
      ],
      "kind": "event",
      "provider": "mft",
      "module": "windows",
      "dataset": "windows.mft"
    },
    "windows": {
      "mft": {
        "record": {
          "number": 0,
          "name": "$MFT",
          "path": "$MFT"
        },
        "header": {
          "signature": [
            70,
            73,
            76,
            69
          ],
          "usa_offset": 48,
          "usa_size": 3,
          "metadata_transaction_journal": 77648146,
          "sequence": 1,
          "hard_link_count": 1,
          "first_attribute_record_offset": 56,
          "flags": "ALLOCATED",
          "used_entry_size": 424,
          "total_entry_size": 1024,
          "base_reference": {
            "entry": 0,
            "sequence": 0
          },
          "first_attribute_id": 6
        },
        "attribute": {
          "type": "StandardInformation",
          "macb_type": "M",
          "header": {
            "record_length": 96,
            "form_code": 0,
            "residential_header": {
              "data_size": 72,
              "index_flag": 0,
              "padding": 0
            },
            "name_size": 0,
            "name_offset": null,
            "data_flags": "(empty)",
            "instance": 0,
            "name": "",
            "start_offset": 56
          },
          "data": {
            "file_flags": "FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM",
            "max_version": 0,
            "version": 0,
            "class_id": 0,
            "owner_id": 0,
            "security_id": 256,
            "quota": 0,
            "usn": 0
          }
        },
        "valid_fixup": true
      }
    },
    "log": {
      "file": {
        "path": "/path/to/your/MFT"
      }
    },
    "tags": [
      "mft"
    ]
  }
]
```


## Installation

### From PyPI

```bash
$ pip install mft2es
```


### With uv

```bash
$ uv add mft2es
```


### From GitHub Releases

Standalone binaries are available from GitHub Releases for systems without a Python environment.

```bash
$ chmod +x ./mft2es
$ ./mft2es {{options...}}
```

```powershell
> mft2es.exe {{options...}}
```


## Contributing

The source code for **mft2es** is hosted on GitHub: https://github.com/sumeshi/mft2es.
Please report issues and feature requests. :sushi: :sushi: :sushi:


## Included in

- [Tsurugi Linux [Lab]](https://tsurugi-linux.org/) — included in selected releases.

Thank you for your interest in mft2es!

## License

Released under the [MIT](LICENSE) License.


## Third-party licenses

Standalone releases are ZIP archives containing both commands and `LICENSES.txt`
with project, runtime dependency and Python license notices. Keep the notices
with the executables when redistributing them.

For the parser binding, which declares MIT but supplies no license file, the
archive includes the standard MIT text and upstream attribution. See
[.github/LICENSE-NOTES.md](.github/LICENSE-NOTES.md) for provenance.

The standalone binaries distributed via GitHub Releases may bundle the following third-party libraries.
These libraries remain under their original licenses.

### Apache-2.0

- [elasticsearch-py / elasticsearch](https://github.com/elastic/elasticsearch-py) — licensed under the Apache License 2.0.
  - Bundled version: `elasticsearch==9.6.2`
  - License text: https://github.com/elastic/elasticsearch-py/blob/main/LICENSE

### MIT

- [mft / pymft-rs](https://github.com/omerbenamram/pymft-rs) — licensed under the MIT License.
  - Bundled version: `mft==0.11.0`
  - [License declaration](https://github.com/omerbenamram/pymft-rs/blob/68c379722956a34e18b5805414f5d32c304e036a/pyproject.toml) and [bundled MIT text](LICENSES/mft-0.11.0.txt)

- [urllib3](https://github.com/urllib3/urllib3) — licensed under the MIT License.
  - Bundled version: `urllib3==2.8.1`
  - License text: https://github.com/urllib3/urllib3/blob/main/LICENSE.txt

### BSD-3-Clause

- [msgspec](https://github.com/msgspec/msgspec) — licensed under the BSD 3-Clause License.
  - Bundled version: `msgspec==0.23.0`
  - License text: https://github.com/msgspec/msgspec/blob/0.23.0/LICENSE

### MIT and MPL-2.0

- [tqdm](https://github.com/tqdm/tqdm) — licensed under MIT, with MPL-2.0-covered files/components.
  - Bundled version: `tqdm==4.70.2`
  - License text: https://github.com/tqdm/tqdm/blob/master/LICENCE
