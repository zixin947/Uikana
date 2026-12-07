package event

// Attachment is an image the host stored under .uikana-kernel/attachments and a
// message references. Path is workspace-relative and slash-separated.
type Attachment struct {
	Path string
}
