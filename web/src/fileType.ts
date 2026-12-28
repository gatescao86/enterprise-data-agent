import { isChart } from './api'

// What kind of file a name is, for its label and tile colour.
export function fileType(name: string): { label: string; color: string } {
  if (isChart(name)) return { label: 'Chart', color: 'bg-[#8b5cf6]' }
  const ext = name.toLowerCase().split('.').pop() ?? ''
  if (ext === 'pdf') return { label: 'PDF', color: 'bg-[#fa423e]' }
  if (['csv', 'xlsx', 'xls'].includes(ext)) return { label: 'Spreadsheet', color: 'bg-[#10a37f]' }
  if (['png', 'jpg', 'jpeg', 'webp', 'svg'].includes(ext)) return { label: 'Image', color: 'bg-[#3e8afa]' }
  return { label: 'Document', color: 'bg-gray-500' }
}
