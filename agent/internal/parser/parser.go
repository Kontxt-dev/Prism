package parser

import (
	"crypto/sha256"
	"encoding/hex"
	"path/filepath"
	"regexp"
	"strings"
)

type Symbol struct {
	Kind          string `json:"kind"`
	Name          string `json:"name"`
	QualifiedName string `json:"qualified_name"`
	StartLine     int    `json:"start_line"`
	EndLine       int    `json:"end_line"`
	Signature     string `json:"signature"`
	SignatureHash string `json:"signature_hash"`
}

type Edge struct {
	FromQualified string  `json:"from_qualified"`
	ToName        string  `json:"to_name"`
	EdgeType      string  `json:"edge_type"`
	Confidence    float64 `json:"confidence"`
	ConfLabel     string  `json:"confidence_label"`
}

type Result struct {
	Symbols []Symbol `json:"symbols"`
	Edges   []Edge   `json:"edges"`
	Imports []string `json:"imports"`
}

var (
	pyClass   = regexp.MustCompile(`^class\s+([A-Za-z_][\w]*)\s*[\(:]`)
	pyFunc    = regexp.MustCompile(`^(?:async\s+)?def\s+([A-Za-z_][\w]*)\s*\(`)
	goFunc    = regexp.MustCompile(`^func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*\(`)
	goType    = regexp.MustCompile(`^type\s+([A-Za-z_]\w*)\s+`)
	jsClass   = regexp.MustCompile(`^(?:export\s+)?class\s+([A-Za-z_]\w*)`)
	jsFunc    = regexp.MustCompile(`^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(`)
	rsStruct  = regexp.MustCompile(`^(?:pub\s+)?struct\s+([A-Za-z_]\w*)`)
	rsFn      = regexp.MustCompile(`^(?:pub\s+)?fn\s+([A-Za-z_]\w*)\s*\(`)
	javaClass = regexp.MustCompile(`^(?:public\s+)?(?:class|interface)\s+([A-Za-z_]\w*)`)
	javaMeth  = regexp.MustCompile(`^\s*(?:public|private|protected)?\s*(?:static\s+)?[\w<>,\s]+\s+([A-Za-z_]\w*)\s*\(`)
	callPat   = regexp.MustCompile(`\b([A-Za-z_][\w]*)\s*\(`)
)

func ParseFile(path, language, source string) Result {
	switch language {
	case "python":
		return parsePython(path, source)
	case "go":
		return parseGo(path, source)
	case "javascript", "typescript":
		return parseJS(path, source)
	case "rust":
		return parseRust(path, source)
	case "java":
		return parseJava(path, source)
	case "ruby":
		return parseRuby(path, source)
	case "php":
		return parsePHP(path, source)
	case "c", "cpp":
		return parseC(path, source)
	default:
		ext := strings.ToLower(filepath.Ext(path))
		langMap := map[string]string{
			".py": "python", ".go": "go", ".js": "javascript", ".jsx": "javascript",
			".ts": "typescript", ".tsx": "typescript", ".rs": "rust", ".java": "java",
			".rb": "ruby", ".php": "php", ".c": "c", ".cpp": "cpp", ".h": "c", ".hpp": "cpp",
		}
		if l, ok := langMap[ext]; ok {
			return ParseFile(path, l, source)
		}
	}
	return Result{}
}

func parsePython(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	stack := []string{}
	labelIndex := map[string]string{}

	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
		labelIndex[name] = qname
		labelIndex[qname] = qname
	}

	addSym("module", module, module, 1, "module "+module)

	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "import ") || strings.HasPrefix(trimmed, "from ") {
			result.Imports = append(result.Imports, trimmed)
			continue
		}
		if m := pyClass.FindStringSubmatch(trimmed); len(m) == 2 {
			qname := m[1]
			if len(stack) > 0 {
				qname = strings.Join(append(stack, m[1]), ".")
			}
			addSym("class", m[1], qname, ln, trimmed)
			stack = append(stack, m[1])
			continue
		}
		if m := pyFunc.FindStringSubmatch(trimmed); len(m) == 2 {
			qname := m[1]
			kind := "function"
			if len(stack) > 0 {
				qname = strings.Join(append(stack, m[1]), ".")
				kind = "method"
			}
			addSym(kind, m[1], qname, ln, trimmed)
			body := collectIndentedBlock(lines, i+1)
			for _, call := range findCalls(body, labelIndex) {
				result.Edges = append(result.Edges, Edge{
					FromQualified: qname, ToName: call, EdgeType: "calls",
					Confidence: 0.8, ConfLabel: "inferred",
				})
			}
		}
	}
	for _, imp := range result.Imports {
		result.Edges = append(result.Edges, Edge{
			FromQualified: module, ToName: imp, EdgeType: "imports",
			Confidence: 0.95, ConfLabel: "extracted",
		})
	}
	return result
}

func parseGo(path, source string) Result {
	pkg := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	labelIndex := map[string]string{}

	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
		labelIndex[name] = qname
	}
	addSym("module", pkg, pkg, 1, "package "+pkg)

	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "package ") {
			pkg = strings.TrimSpace(strings.TrimPrefix(trimmed, "package "))
		}
		if strings.HasPrefix(trimmed, "import ") {
			result.Imports = append(result.Imports, trimmed)
		}
		if m := goType.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("class", m[1], m[1], ln, trimmed)
		}
		if m := goFunc.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("function", m[1], m[1], ln, trimmed)
			body := collectBraceBlock(lines, i)
			for _, call := range findCalls(body, labelIndex) {
				result.Edges = append(result.Edges, Edge{
					FromQualified: m[1], ToName: call, EdgeType: "calls",
					Confidence: 0.8, ConfLabel: "inferred",
				})
			}
		}
	}
	return result
}

func parseJS(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	stack := []string{}
	labelIndex := map[string]string{}

	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
		labelIndex[name] = qname
	}
	addSym("module", module, module, 1, "module "+module)

	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "import ") {
			result.Imports = append(result.Imports, trimmed)
		}
		if m := jsClass.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("class", m[1], m[1], ln, trimmed)
			stack = append(stack, m[1])
		}
		if m := jsFunc.FindStringSubmatch(trimmed); len(m) == 2 {
			qname := m[1]
			kind := "function"
			if len(stack) > 0 {
				qname = stack[len(stack)-1] + "." + m[1]
				kind = "method"
			}
			addSym(kind, m[1], qname, ln, trimmed)
			body := collectBraceBlock(lines, i)
			for _, call := range findCalls(body, labelIndex) {
				result.Edges = append(result.Edges, Edge{
					FromQualified: qname, ToName: call, EdgeType: "calls",
					Confidence: 0.8, ConfLabel: "inferred",
				})
			}
		}
	}
	return result
}

func parseRust(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
	}
	addSym("module", module, module, 1, "mod "+module)
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "use ") {
			result.Imports = append(result.Imports, trimmed)
		}
		if m := rsStruct.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("class", m[1], m[1], ln, trimmed)
		}
		if m := rsFn.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("function", m[1], m[1], ln, trimmed)
		}
	}
	return result
}

func parseJava(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	stack := []string{}
	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
	}
	addSym("module", module, module, 1, "module "+module)
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "import ") {
			result.Imports = append(result.Imports, trimmed)
		}
		if m := javaClass.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("class", m[1], m[1], ln, trimmed)
			stack = append(stack, m[1])
		}
		if m := javaMeth.FindStringSubmatch(trimmed); len(m) == 2 && m[1] != "if" && m[1] != "for" {
			qname := m[1]
			if len(stack) > 0 {
				qname = stack[len(stack)-1] + "." + m[1]
			}
			addSym("method", m[1], qname, ln, trimmed)
		}
	}
	return result
}

func parseRuby(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
	}
	addSym("module", module, module, 1, "module "+module)
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "class ") {
			parts := strings.Fields(trimmed)
			if len(parts) >= 2 {
				addSym("class", parts[1], parts[1], ln, trimmed)
			}
		}
		if strings.HasPrefix(trimmed, "def ") {
			parts := strings.Fields(trimmed)
			if len(parts) >= 2 {
				name := strings.TrimSuffix(parts[1], "(")
				addSym("method", name, name, ln, trimmed)
			}
		}
	}
	return result
}

func parsePHP(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
	}
	addSym("module", module, module, 1, "module "+module)
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "use ") {
			result.Imports = append(result.Imports, trimmed)
		}
		if strings.HasPrefix(trimmed, "class ") {
			parts := strings.Fields(trimmed)
			if len(parts) >= 2 {
				addSym("class", parts[1], parts[1], ln, trimmed)
			}
		}
		if strings.HasPrefix(trimmed, "function ") {
			parts := strings.Fields(trimmed)
			if len(parts) >= 2 {
				name := strings.TrimSuffix(parts[1], "(")
				addSym("function", name, name, ln, trimmed)
			}
		}
	}
	return result
}

func parseC(path, source string) Result {
	module := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lines := strings.Split(source, "\n")
	var result Result
	fnPat := regexp.MustCompile(`^[\w\s\*]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{`)
	addSym := func(kind, name, qname string, line int, sig string) {
		result.Symbols = append(result.Symbols, Symbol{
			Kind: kind, Name: name, QualifiedName: qname,
			StartLine: line, EndLine: line, Signature: sig, SignatureHash: hashText(sig),
		})
	}
	addSym("module", module, module, 1, "module "+module)
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		ln := i + 1
		if strings.HasPrefix(trimmed, "#include") {
			result.Imports = append(result.Imports, trimmed)
		}
		if m := fnPat.FindStringSubmatch(trimmed); len(m) == 2 {
			addSym("function", m[1], m[1], ln, trimmed)
		}
	}
	return result
}

func collectIndentedBlock(lines []string, start int) string {
	if start >= len(lines) {
		return ""
	}
	baseIndent := indentLevel(lines[start])
	var parts []string
	for i := start; i < len(lines); i++ {
		if strings.TrimSpace(lines[i]) == "" {
			continue
		}
		if indentLevel(lines[i]) < baseIndent && i > start {
			break
		}
		parts = append(parts, lines[i])
	}
	return strings.Join(parts, "\n")
}

func collectBraceBlock(lines []string, start int) string {
	var parts []string
	depth := 0
	started := false
	for i := start; i < len(lines); i++ {
		parts = append(parts, lines[i])
		for _, ch := range lines[i] {
			if ch == '{' {
				depth++
				started = true
			}
			if ch == '}' {
				depth--
			}
		}
		if started && depth <= 0 {
			break
		}
	}
	return strings.Join(parts, "\n")
}

func indentLevel(line string) int {
	n := 0
	for _, ch := range line {
		if ch == ' ' {
			n++
		} else if ch == '\t' {
			n += 4
		} else {
			break
		}
	}
	return n
}

func findCalls(body string, labelIndex map[string]string) []string {
	seen := map[string]struct{}{}
	var calls []string
	for _, m := range callPat.FindAllStringSubmatch(body, -1) {
		name := m[1]
		if name == "if" || name == "for" || name == "while" || name == "return" || name == "print" {
			continue
		}
		if _, ok := labelIndex[name]; ok {
			if _, dup := seen[name]; !dup {
				seen[name] = struct{}{}
				calls = append(calls, name)
			}
		}
	}
	return calls
}

func hashText(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}
