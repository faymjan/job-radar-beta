import type { Component } from 'vue'

export type WorkspaceNavItem = {
  id: string
  label: string
  description: string
  path: string
  icon: Component
  tone?: string
}

export type WorkspaceNavGroup = {
  label: string
  items: WorkspaceNavItem[]
}
