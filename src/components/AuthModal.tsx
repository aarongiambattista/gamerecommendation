import React, { useState } from 'react';
import type { AuthUser } from '../types';
import { CloseIcon, MailIcon, UserIcon } from './Icons';

interface AuthModalProps {
  open: boolean;
  user: AuthUser | null;
  currentPath: string;
  onClose: () => void;
  onRequestLink: (email: string, redirectPath: string) => Promise<string>;
  onLogout: () => void;
}

export const AuthModal: React.FC<AuthModalProps> = ({
  open,
  user,
  currentPath,
  onClose,
  onRequestLink,
  onLogout,
}) => {
  const [email, setEmail] = useState('');
  const [sending, setSending] = useState(false);
  const [sentMessage, setSentMessage] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    setSending(true);
    setErrorMsg('');
    setSentMessage('');
    try {
      const msg = await onRequestLink(email.trim(), currentPath);
      setSentMessage(msg);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to send login link.');
    } finally {
      setSending(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="card auth-modal">
        <div className="auth-modal__header">
          <h2 id="auth-modal-title" className="section-h2 section-h2--sm">
            {user ? 'Your Nextplay Account' : 'Save your games & recommendations'}
          </h2>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            aria-label="Close account dialog"
          >
            <CloseIcon size={18} />
          </button>
        </div>

        {user ? (
          <div className="auth-modal__signed-in">
            <div className="auth-user-pill">
              <UserIcon size={16} />
              <span>{user.email}</span>
            </div>
            <p className="muted-copy">
              Your Board games, Video games, Podcasts, Future list, and recommendations are automatically saved to Azure SQL whenever you make a change.
            </p>
            <div className="auth-modal__footer">
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => {
                  onLogout();
                  onClose();
                }}
              >
                Sign out on this device
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="auth-form">
            <p className="muted-copy">
              No password needed. Enter your email to create an account or sign back in — we&apos;ll send a one-time link that syncs your Board games, Video games, Podcasts, Future list, and recommendations.
            </p>

            <div className="field-group">
              <label htmlFor="magic-email-input" className="field-label">
                Email address
              </label>
              <input
                id="magic-email-input"
                type="email"
                required
                className="text-input"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={sending}
                autoFocus
              />
            </div>

            <button
              type="submit"
              className="btn btn--primary btn--full"
              disabled={sending || !email.trim()}
            >
              <MailIcon size={16} />
              <span>{sending ? 'Sending link…' : 'Email me a Login Link'}</span>
            </button>

            <div role="status" aria-live="polite">
              {sentMessage && <p className="steam-status">{sentMessage}</p>}
            </div>

            {errorMsg && (
              <div role="alert" className="steam-alert">
                <span>{errorMsg}</span>
              </div>
            )}
          </form>
        )}
      </div>
    </div>
  );
};
