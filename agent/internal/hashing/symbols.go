package hashing

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
)

func SHA256Text(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

func SymbolID(projectID, filePath, qualifiedName, signatureHash string) string {
	payload := fmt.Sprintf("%s|%s|%s|%s", projectID, filePath, qualifiedName, signatureHash)
	return SHA256Text(payload)
}

func EdgeID(fromSymbolID, toName, edgeType string) string {
	return SHA256Text(fmt.Sprintf("%s|%s|%s", fromSymbolID, toName, edgeType))
}
