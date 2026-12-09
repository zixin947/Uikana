package acp

import (
	"reflect"
	"strings"
	"testing"

	"uikana/kernel/internal/contract/event"
)

func TestAskQuestionAnswers(t *testing.T) {
	questions := []event.AskQuestion{
		{ID: "q1", Options: []event.AskOption{{Label: "A"}, {Label: "B"}}},
		{ID: "q2", Multi: true, Options: []event.AskOption{{Label: "X"}, {Label: "Y"}}},
	}
	got := askQuestionAnswers(questions, []askReplyAnswer{
		{QuestionID: "q1", Other: "  都不要​ "},
		{QuestionID: "q2", Selected: []string{"Y", "X"}, Other: "还有 Z"},
	})
	want := []event.AskAnswer{
		{QuestionID: "q1", Selected: []string{"in their own words: 都不要"}},
		{QuestionID: "q2", Selected: []string{"Y", "X", "in their own words: 还有 Z"}},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("answers = %#v", got)
	}
	if got := askQuestionAnswers(questions, []askReplyAnswer{{QuestionID: "q1"}}); got != nil {
		t.Fatalf("empty answer should leave nothing, got %#v", got)
	}

	for name, replies := range map[string][]askReplyAnswer{
		"unknown question": {{QuestionID: "q9", Selected: []string{"A"}}},
		"unknown label":    {{QuestionID: "q1", Selected: []string{"C"}}},
		"two picks":        {{QuestionID: "q1", Selected: []string{"A", "B"}}},
		"pick and own":     {{QuestionID: "q1", Selected: []string{"A"}, Other: "C"}},
		"repeated label":   {{QuestionID: "q2", Selected: []string{"X", "X"}}},
		"answered twice":   {{QuestionID: "q1", Selected: []string{"A"}}, {QuestionID: "q1", Selected: []string{"B"}}},
		"own too long":     {{QuestionID: "q2", Other: strings.Repeat("长", askOwnAnswerLimit+1)}},
	} {
		if got := askQuestionAnswers(questions, replies); got != nil {
			t.Errorf("%s: want decline, got %#v", name, got)
		}
	}
}
