package acp

import (
	"context"
	"encoding/json"

	"uikana/kernel/internal/session/control"
	"uikana/kernel/internal/tools/jobs"
)

type commandJob struct {
	jobs.View
	Output string `json:"output"`
}

func (s *service) sessionCommandJobs(_ context.Context, raw json.RawMessage) (any, error) {
	var p struct {
		SessionID string `json:"sessionId"`
	}
	if json.Unmarshal(raw, &p) != nil || s.info.ChatOnly {
		return nil, &RPCError{Code: ErrInvalidParams, Message: "无效的命令任务查询"}
	}
	sess := s.session(p.SessionID)
	if sess == nil {
		return nil, &RPCError{Code: ErrInvalidParams, Message: "会话不存在"}
	}
	controller, ok := sess.currentCtrl().(interface {
		control.BackgroundJobs
		Jobs() []jobs.View
		EndedJobs() []jobs.View
	})
	if !ok {
		return nil, &RPCError{Code: ErrInvalidRequest, Message: "本会话没有命令任务"}
	}
	result := make([]commandJob, 0)
	for _, view := range [][]jobs.View{controller.Jobs(), controller.EndedJobs()} {
		for i := len(view) - 1; i >= 0 && len(result) < 24; i-- {
			job := view[i]
			if job.Kind != "bash" {
				continue
			}
			tail, _ := controller.JobPeek(job.ID, 4096)
			result = append(result, commandJob{View: job, Output: tail.Text})
		}
	}
	return map[string]any{"jobs": result}, nil
}

func (s *service) sessionCommandStop(_ context.Context, raw json.RawMessage) (any, error) {
	var p struct {
		SessionID string `json:"sessionId"`
		ID        string `json:"id"`
		Kind      string `json:"kind"`
	}
	if json.Unmarshal(raw, &p) != nil || s.info.ChatOnly || p.ID == "" {
		return nil, &RPCError{Code: ErrInvalidParams, Message: "无效的命令停止请求"}
	}
	sess := s.session(p.SessionID)
	if sess == nil {
		return nil, &RPCError{Code: ErrInvalidParams, Message: "会话不存在"}
	}
	stopped := false
	switch p.Kind {
	case "call":
		if ctrl, ok := sess.currentCtrl().(control.ToolCallStopper); ok {
			stopped = ctrl.CancelToolCall(p.ID)
		}
	case "job":
		if ctrl, ok := sess.currentCtrl().(control.BackgroundJobs); ok {
			stopped = ctrl.CancelJob(p.ID)
		}
	}
	return map[string]bool{"stopping": stopped}, nil
}
