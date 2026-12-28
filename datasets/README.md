# Datasets

`generate.py SIZE FOLDER` writes three synthetic files with a fixed seed. It stops if a checksum
differs from `checksums.md5`.

| File | Content | Rows, `small` | Rows, `medium` |
| --- | --- | --- | --- |
| `blobs.csv` | 8 features around 4 centres, for K-Means | 20,000 | 1,000,000 |
| `classes.csv` | 10 features and a label of 0 or 1, for logistic regression | 20,000 | 1,000,000 |
| `words.txt` | 10 words per line, for WordCount | 20,000 | 1,000,000 |

`small` files are 1 to 2 MB and `medium` files 60 to 77 MB. The files are not in git.
