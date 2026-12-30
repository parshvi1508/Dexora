-- Migration 012: several people in one workspace, with roles, and failed runs explained without a click

CREATE TABLE IF NOT EXISTS workspace_members (
    tenant_id TEXT NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    joined_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_workspace_members_user ON workspace_members (user_id);
INSERT INTO workspace_members (tenant_id, user_id, role)
    SELECT tenant_id, id, 'owner' FROM users ON CONFLICT DO NOTHING;

-- An invite works once. Only the hash of its token is stored.
CREATE TABLE IF NOT EXISTS workspace_invites (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('member', 'viewer')),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workspace_invites_tenant ON workspace_invites (tenant_id);

CREATE TABLE IF NOT EXISTS workspace_settings (
    tenant_id TEXT PRIMARY KEY,
    explain_failures BOOLEAN NOT NULL DEFAULT FALSE
);

-- Whose browser session or personal key this is. It stops working when they leave the workspace.
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE CASCADE;
UPDATE api_keys k SET user_id = u.id FROM users u
    WHERE k.tenant_id = u.tenant_id AND k.scope = 'admin' AND k.user_id IS NULL;
