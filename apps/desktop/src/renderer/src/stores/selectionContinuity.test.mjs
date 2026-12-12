/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { useComposerDraftsStore } from './composerDrafts.ts'
import { useExtensionsStore } from './extensions.ts'

function open(context) {
  const pinia = createPinia()
  setActivePinia(pinia)
  context.after(() => disposePinia(pinia))
  const registry = useExtensionsStore()
  const drafts = useComposerDraftsStore()
  registry.activeConversationId = 'reader'
  registry.overridesKnown = true
  registry.skills = [{ id: 'library', name: '书目', enabled: true, validationStatus: 'valid' }]
  return { drafts, registry }
}

test('菜单选择与斜杠引用共用单轮草稿，移除不影响另一会话', (context) => {
  const { drafts, registry } = open(context)
  const other = drafts.get('other')
  other.skillIds.push('library')
  registry.toggleConversationSkill('reader', 'library')
  assert.deepEqual(drafts.get('reader').skillIds, ['library'])
  assert.deepEqual(registry.selectedSkillIds('reader'), ['library'])
  registry.toggleConversationSkill('reader', 'library')
  assert.deepEqual(drafts.get('reader').skillIds, [])
  assert.deepEqual(other.skillIds, ['library'])
})

test('会话限制未读完或扩展已停用时保留草稿，但不允许显式调用', (context) => {
  const { drafts, registry } = open(context)
  const draft = drafts.get('reader')
  draft.text = '整理借阅记录'
  registry.isLoadingOverrides = true
  registry.toggleConversationSkill('reader', 'library')
  assert.deepEqual(draft.skillIds, [])
  registry.isLoadingOverrides = false
  registry.toggleConversationSkill('reader', 'library')
  registry.disabledSkillIds = ['library']
  assert.deepEqual(registry.selectedSkillIds('reader'), [])
  assert.deepEqual(draft.skillIds, ['library'])
  registry.toggleConversationSkill('reader', 'library')
  assert.deepEqual(draft.skillIds, [])
  registry.disabledSkillIds = []
  registry.skills[0].enabled = false
  registry.toggleConversationSkill('reader', 'library')
  assert.deepEqual(draft.skillIds, [])
  assert.equal(draft.text, '整理借阅记录')
})

test('上次发送失败只能恢复原会话的空草稿，不能覆盖新输入', (context) => {
  const { drafts, registry } = open(context)
  drafts.get('reader').text = '第一轮'
  registry.toggleConversationSkill('reader', 'library')
  const saved = drafts.capture('reader')
  drafts.clear('reader')
  assert.deepEqual(registry.selectedSkillIds('reader'), [])
  drafts.restoreIfEmpty('reader', saved)
  assert.deepEqual(registry.selectedSkillIds('reader'), ['library'])
  drafts.clear('reader')
  drafts.get('reader').text = '第二轮'
  drafts.restoreIfEmpty('reader', saved)
  assert.equal(drafts.get('reader').text, '第二轮')
  assert.deepEqual(registry.selectedSkillIds('reader'), [])
})
