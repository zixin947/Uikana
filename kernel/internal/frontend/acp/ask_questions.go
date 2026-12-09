// ask_questions.go — the agent's questions as one card, for a client that can draw it.
package acp

import (
	"context"
	"encoding/json"
	"strings"
	"unicode/utf8"

	"uikana/kernel/internal/contract/event"
)

// The permission round-trip carries one label per question, so it cannot hold a
// multi-select answer or an answer in the person's own words. A client that
// declares _meta["uikana.local"]["askQuestions"]["supported"] in initialize gets
// the whole ask in one vendor request instead.
const (
	askQuestionsMethod = "_uikana.local/session/ask"
	askOwnAnswerLimit  = 4096
)

type askQuestionsReply struct {
	Outcome string           `json:"outcome"`
	Answers []askReplyAnswer `json:"answers"`
}

type askReplyAnswer struct {
	QuestionID string   `json:"questionId"`
	Selected   []string `json:"selected"`
	Other      string   `json:"other"`
}

func (s *updateSink) bindAskQuestions(caps ClientCapabilities) {
	s.askQuestions = clientVendorCapability(caps, "askQuestions")
}

// requestAskQuestions returns nil, which the tool reads as the person declining
// to choose, unless the client answered.
func (s *updateSink) requestAskQuestions(ctx context.Context, a event.Ask) []event.AskAnswer {
	questions := make([]map[string]any, 0, len(a.Questions))
	for _, q := range a.Questions {
		options := make([]map[string]string, 0, len(q.Options))
		for _, o := range q.Options {
			options = append(options, map[string]string{"label": o.Label, "description": o.Description})
		}
		questions = append(questions, map[string]any{
			"id": q.ID, "header": q.Header, "question": q.Prompt, "reason": q.Reason,
			"options": options, "multiSelect": q.Multi,
		})
	}
	raw, err := s.conn.Request(ctx, askQuestionsMethod, map[string]any{
		"sessionId": s.sessionID, "askId": a.ID, "questions": questions,
	})
	var reply askQuestionsReply
	if err != nil || json.Unmarshal(raw, &reply) != nil || reply.Outcome != "answered" {
		return nil
	}
	return askQuestionAnswers(a.Questions, reply.Answers)
}

// askQuestionAnswers checks the reply against what was asked, since the client's
// validation is not the agent's: an unknown question, a label outside the
// options, two picks for a single choice or an over-long answer declines the
// whole card rather than reaching the model as something the person did not say.
func askQuestionAnswers(questions []event.AskQuestion, replies []askReplyAnswer) []event.AskAnswer {
	byID := make(map[string]event.AskQuestion, len(questions))
	for _, q := range questions {
		byID[q.ID] = q
	}
	answered := make(map[string]bool, len(replies))
	var out []event.AskAnswer
	for _, reply := range replies {
		q, ok := byID[reply.QuestionID]
		if !ok || answered[q.ID] || utf8.RuneCountInString(reply.Other) > askOwnAnswerLimit {
			return nil
		}
		answered[q.ID] = true
		picked := make(map[string]bool, len(reply.Selected))
		values := make([]string, 0, len(reply.Selected)+1)
		for _, label := range reply.Selected {
			if !hasOption(q, label) || picked[label] {
				return nil
			}
			picked[label] = true
			values = append(values, label)
		}
		if own := strings.TrimSpace(clipPlain(reply.Other, askOwnAnswerLimit)); own != "" {
			values = append(values, "in their own words: "+own)
		}
		if !q.Multi && len(values) > 1 {
			return nil
		}
		if len(values) > 0 {
			out = append(out, event.AskAnswer{QuestionID: q.ID, Selected: values})
		}
	}
	return out
}
