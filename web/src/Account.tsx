import { useState } from 'react'
import ConfirmDialog from './ConfirmDialog'
import { Menu } from './Controls'
import { type Me, deleteAccount, signOut } from './api'
import { MoreIcon } from './Icons'

const SELF_HOST_URL = 'https://github.com/gatescao86/enterprise-data-agent/blob/main/docs/self-host.md'

// Shown signed out in the hosted demo.
export function SignInPage({ me }: { me: Me }) {
  const outcome = new URLSearchParams(location.search).get('signin')
  const providers = me.providers ?? []
  return (
    <div className="h-screen overflow-y-auto bg-[#f8f9fb]">
      <div className="mx-auto flex max-w-md flex-col items-center px-6 pt-[18vh] pb-16 text-center">
        <h1 className="text-4xl font-semibold tracking-tight text-gray-900">Enterprise Data Agent</h1>
        <p className="mt-4 text-lg text-gray-500">An AI-powered professional workspace built on curated data.</p>
        <div className="mt-10 w-full space-y-3">
          {providers.map((provider) => (
            <a
              key={provider}
              href={`/auth/${provider}/login`}
              className="block w-full rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm font-medium text-gray-900 hover:border-gray-300 hover:shadow-sm"
            >
              Continue with {provider === 'github' ? 'GitHub' : 'Google'}
            </a>
          ))}
          {providers.length === 0 && <p className="text-sm text-gray-500">Sign-in is not set up yet.</p>}
        </div>
        {outcome === 'failed' && <p className="mt-4 text-sm text-red-600">Sign-in didn't work. Try again.</p>}
        {outcome === 'full' && (
          <p className="mt-4 text-sm text-red-600">The demo isn't taking new accounts today. Try again tomorrow.</p>
        )}
        <p className="mt-10 text-sm leading-relaxed text-gray-500">
          The demo answers one question per account; you can explore the rest. To use your own Anthropic and
          Snowflake accounts,{' '}
          <a href={SELF_HOST_URL} className="text-gray-800 underline">
            run it yourself
          </a>
          .
        </p>
      </div>
    </div>
  )
}

// In place of the composer when no question can be asked.
export function LockedNotice({ message }: { message: string }) {
  return (
    <div className="rounded-[24px] border border-gray-200 bg-gray-50 px-5 py-4 text-sm text-gray-600">
      <p>{message}</p>
      <p className="mt-1 text-gray-500">
        Browse the demo projects in the sidebar, or{' '}
        <a href={SELF_HOST_URL} className="text-gray-800 underline">
          run it with your own keys
        </a>
        .
      </p>
    </div>
  )
}

// In place of the composer in someone else's demo project.
export function DemoNotice() {
  return (
    <div className="rounded-[24px] border border-gray-200 bg-gray-50 px-5 py-4 text-sm text-gray-600">
      This is a demo project: you can explore it, but not change it.
    </div>
  )
}

// The sidebar's account menu (hosted mode): Usage for owners, sign out, delete the account.
export function UserMenu({ me, onUsage }: { me: Me; onUsage: () => void }) {
  const [confirming, setConfirming] = useState(false)
  const user = me.user!
  const items = [
    ...(user.role === 'owner' ? [{ label: 'Usage and limits', onClick: onUsage }] : []),
    {
      label: 'Sign out',
      onClick: async () => {
        await signOut()
        location.assign('/')
      },
    },
    { label: 'Delete account', danger: true, onClick: () => setConfirming(true) },
  ]
  return (
    <div className="mt-2 flex items-center gap-2 border-t border-white/10 pt-2 pl-3">
      <div className="min-w-0 flex-1 text-sm">
        <div className="truncate text-white">{user.name}</div>
        <div className="truncate text-xs text-white/60">{user.email}</div>
      </div>
      <Menu
        label="Account"
        icon={<MoreIcon className="size-4" />}
        buttonClassName="rounded-md px-2 py-1 text-white/70 hover:bg-white/15 hover:text-white"
        items={items}
      />
      {confirming && (
        <ConfirmDialog
          title="Delete your account?"
          message="Your chats, projects and files will be permanently deleted."
          confirmLabel="Delete"
          workingLabel="Deleting…"
          danger
          onConfirm={async () => {
            await deleteAccount()
            location.assign('/')
          }}
          onClose={() => setConfirming(false)}
        />
      )}
    </div>
  )
}
