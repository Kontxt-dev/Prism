package contextbridge

import (
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/prism-app/prism-agent/internal/api"
	"github.com/prism-app/prism-agent/internal/cursorcache"
	"github.com/prism-app/prism-agent/internal/packmeta"
	"github.com/prism-app/prism-agent/internal/store"
)

// FetchFormattedPrompt loads local settings/config and returns formatted_prompt.
// Fail-open: returns ("", nil) when auto-attach is off or any error occurs.
// On success, writes ~/.prism/packs/last.json and marks Cursor prism_called.
func FetchFormattedPrompt(query, projectID, provider string) (string, error) {
	resp, err := fetchContext(query, projectID, provider, false)
	if err != nil || resp == nil {
		return "", nil
	}
	return resp.FormattedPrompt, nil
}

// FetchFormattedPromptStrict is like FetchFormattedPrompt but surfaces errors
// (used by desktop diagnostics, not hooks).
func FetchFormattedPromptStrict(query, projectID, provider string) (string, error) {
	resp, err := fetchContext(query, projectID, provider, true)
	if err != nil {
		return "", err
	}
	if resp == nil {
		return "", nil
	}
	return resp.FormattedPrompt, nil
}

func fetchContext(query, projectID, provider string, strict bool) (*api.ContextResponse, error) {
	query = strings.TrimSpace(query)
	if query == "" {
		if strict {
			return nil, fmt.Errorf("query is required")
		}
		return nil, nil
	}

	settings, err := store.LoadSettings()
	if err != nil {
		if strict {
			return nil, err
		}
		return nil, nil
	}
	if !settings.AutoAttach {
		return nil, nil
	}

	cfg, err := store.LoadConfig()
	if err != nil {
		if strict {
			return nil, err
		}
		return nil, nil
	}
	if cfg.DeviceToken == "" {
		if strict {
			return nil, fmt.Errorf("agent not paired")
		}
		return nil, nil
	}

	pid := strings.TrimSpace(projectID)
	if pid == "" {
		pid = strings.TrimSpace(settings.ProjectID)
	}
	if pid == "" {
		pid = strings.TrimSpace(cfg.ProjectID)
	}
	if pid == "" && strict {
		return nil, fmt.Errorf("project_id is required — set active project in Prism Agent")
	}

	if provider == "" {
		provider = "cursor"
	}

	client := api.New(cfg.APIURL, cfg.DeviceToken)
	resp, err := client.FetchContext(api.ContextRequest{
		ProjectID: pid,
		Query:     query,
		Limit:     12,
		Provider:  provider,
	})
	if err != nil {
		if strict {
			return nil, err
		}
		fmt.Fprintf(os.Stderr, "prism-context: fetch failed: %v\n", err)
		return nil, nil
	}
	if resp == nil {
		return nil, nil
	}
	if resp.FormattedPrompt == "" {
		fmt.Fprintf(os.Stderr, "prism-context: empty formatted_prompt (project_id=%q)\n", pid)
	}

	writePackMeta(resp, query, provider)
	if provider == "cursor" || provider == "" {
		cursorcache.MarkPrismCalled()
	}
	return resp, nil
}

func writePackMeta(resp *api.ContextResponse, query, provider string) {
	if resp == nil {
		return
	}
	hash := resp.PackHash()
	if hash == "" && resp.FormattedPrompt != "" {
		hash = packmeta.HashText(resp.FormattedPrompt)
	}
	ans := resp.AnswerablePtr()
	_ = packmeta.Write(packmeta.Meta{
		Provider:   provider,
		Query:      query,
		PackHash:   hash,
		Confidence: resp.Confidence,
		Answerable: ans,
		Paths:      resp.PrimaryPaths(),
		UpdatedAt:  time.Now().UTC(),
	})
}
