import { FileText } from 'lucide-react'
import { Card } from '@/components/ui/card'

export function EmptyState({ title, description }: { title: string; description: string }) {
  return (
    <Card className="empty-state">
      <span className="empty-icon" aria-hidden="true"><FileText size={44} strokeWidth={1.8} /></span>
      <h2>{title}</h2>
      <p>{description}</p>
    </Card>
  )
}
