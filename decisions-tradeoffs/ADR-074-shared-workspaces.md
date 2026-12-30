# ADR-074: Shared workspaces with invites and three roles

**Status**: Accepted (30 December 2026). Updates ADR-069.

## Context
A GitHub sign-in gave one person one private workspace. A team had to share an admin key: nobody could tell who had it, everyone could do everything, and taking one person out meant a new key for all.

## Decision
- Every workspace has one **owner**, the person whose sign-in made it. The owner invites people as **member** (runs, Why?, tests, keys) or **viewer** (reads only). People, the model key, the setting for failed runs and deleting the workspace are the owner's.
- A person can be in several workspaces and switches between them. A browser session belongs to one workspace at a time, so nothing else in the code had to learn about people: data is still filtered by the tenant of the key.
- The role is read from the membership on every request. Somebody who is removed is out at once.
- A key of type Person belongs to the person who made it, has their role, and ends with the membership. An app key only sends runs and stays.
- A key without a person can work in such a workspace, but never manage people.
- An invite is a link with a random secret. It works once and for 7 days, and only its hash is stored. The secret is in the part of the address after `#`, which browsers do not send to servers, so it is in no log. The page asks before it joins, because a link from a stranger must not move somebody into the stranger's workspace.
- At most 20 people and open invites per workspace.

## Alternatives
- **Invite by GitHub name or email**: names change hands, and email needs a mail service and stored addresses.
- **Use GitHub organisations**: needs a permission to read a person's organisations. Dexora asks for none.
- **Team workspaces apart from personal ones**: cleaner for companies, but one more thing to create before a team can start.
- **Finer rights per run or agent**: nobody asked for them yet.

## Trade-offs
- Whoever gets the link first can join. The owner sees who did, and can remove them.
- Ownership cannot be handed over. If the owner deletes the workspace, it is gone for all.
- One more table is read on every request, by primary key.
