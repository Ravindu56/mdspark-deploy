# Datasets

`generate.py SIZE FOLDER` writes three synthetic files with a fixed seed. It stops if a checksum
differs from `checksums.md5`.

| File | Content | Rows, `small` | Rows, `medium` |
| --- | --- | --- | --- |
| `blobs.csv` | 8 features around 4 centres, for K-Means | 20,000 | 1,000,000 |
| `classes.csv` | 10 features and a label of 0 or 1, for logistic regression | 20,000 | 1,000,000 |
| `words.txt` | 10 words per line, for WordCount | 20,000 | 1,000,000 |

`small` files are 1 to 2 MB and `medium` files 60 to 77 MB. The files are not in git.

The sizes `50mb`, `100mb`, `200mb`, `1gb` and `5gb` are for experiments: each file has that many bytes, rounded up to a whole row. Write each size to a folder with its name, such as `datasets/data/1gb`, because the experiment matrices look there. `5gb` has no checksums yet: generate it once with `--record` and commit `checksums.md5`.

Add `-fN` for another number of features, for example `1gb-f20`. Such a folder has no `words.txt`. The datasets of `m4-training.yaml` take about 9 GB.
