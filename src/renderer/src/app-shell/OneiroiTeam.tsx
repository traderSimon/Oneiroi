import { useRef, useState } from 'react'
import { UsersRound } from 'lucide-react'
import { useTranslate } from '@/i18n/use-translate'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useAppStoreFields, useAppStoreKey } from '@/store/use-app-store-keys'

const service = 'http://127.0.0.1:19827'

export function OneiroiTeam(): React.JSX.Element {
  const t = useTranslate()
  const [open, setOpen] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const frame = useRef<HTMLIFrameElement>(null)
  const repo = useAppStoreFields(['activeRepoId', 'repos'], (s) =>
    s.repos.find((r) => r.id === s.activeRepoId)
  )
  const worktreeId = useAppStoreKey('activeWorktreeId')
  const local = repo && !repo.connectionId && repo.kind !== 'folder' &&
    (!repo.executionHostId || repo.executionHostId === 'local')
  const label = t('oneiroi.team', 'Oneiroi · 项目团队')

  function attachRepo(): void {
    if (local && repo) {
      frame.current?.contentWindow?.postMessage({
        type: 'oneiroi:project',
        repo: repo.path,
        title: repo.displayName,
        worktreeId
      }, service)
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button className="sidebar-toggle" aria-label={label} onClick={() => setOpen(true)}>
            <UsersRound size={16} aria-hidden />
          </button>
        </TooltipTrigger>
        <TooltipContent side="bottom">{label}</TooltipContent>
      </Tooltip>
      <DialogContent
        size="flush"
        aria-describedby={undefined}
        className="h-[92vh] grid-rows-[auto_minmax(0,1fr)] overflow-hidden sm:max-w-[96vw]"
      >
        <div className="flex items-center gap-3 border-b px-4 py-2 pr-12">
          <DialogTitle className="text-sm">{label}</DialogTitle>
          {local && repo && (
            <Button variant="outline" size="sm" onClick={attachRepo}>
              {t('oneiroi.bind', '交给 PM 组队')} · {repo.displayName}
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setAttempt((n) => n + 1)}>
            {t('oneiroi.retry', '重新连接')}
          </Button>
        </div>
        <iframe
          key={attempt}
          className="size-full border-0"
          ref={frame}
          title={label}
          referrerPolicy="no-referrer"
          sandbox="allow-forms allow-scripts allow-same-origin"
          src={service + '/native'}
        />
      </DialogContent>
    </Dialog>
  )
}
