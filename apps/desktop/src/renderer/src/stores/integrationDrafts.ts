import { reactive } from 'vue'
import { defineStore } from 'pinia'
import { integrationPage } from '../lib/integrationPages'

export const useIntegrationDraftsStore = defineStore('integration-drafts', () => {
  const pages = reactive<
    Record<
      string,
      { tab: number; editing: boolean; fields: Record<string, string | boolean>; feedback: string }
    >
  >({})
  function page(id: string): (typeof pages)[string] {
    pages[id] ??= { tab: 0, editing: false, fields: {}, feedback: '' }
    return pages[id]
  }
  function explainPending(id: string): void {
    page(id).feedback = '该功能待接入后端。当前内容仅为页面草稿，尚未保存或建立连接。'
  }
  function clearSecrets(id: string): void {
    for (const field of integrationPage(id)?.fields ?? []) {
      if (field.type === 'password' && pages[id]) delete pages[id].fields[field.key]
    }
  }
  return { pages, page, explainPending, clearSecrets }
})
