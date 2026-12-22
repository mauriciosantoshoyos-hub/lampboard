// Package shared embeds the files that the Daemon and the Editor both use: the
// JSON Schemas and the data files. The Editor reads the same files from disk.
package shared

import "embed"

// Files holds schema/ and data/.
//
//go:embed schema/*.json data/*.json data/apps/*.json data/layouts/*.json
var Files embed.FS
