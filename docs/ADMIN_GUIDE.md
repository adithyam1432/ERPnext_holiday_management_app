# Administrator Guide

## Initial Setup After Installation

1. Open **Holiday Management → Settings** (accessible to `System Manager`).
2. **Holiday Types:** Default types (`Public Holiday`, `Festival Holiday`, `Company Holiday`, `Branch Holiday`, `Department Holiday`, `Optional Holiday`) are seeded automatically. Add or adjust types as needed.
3. **Holiday Priority:** Leave unconfigured until leadership confirms precedence between Company, Branch, and Department holidays on the same date. Once confirmed, tick **Holiday Priority is finalized and enabled** and select the agreed priority order.
4. **Notification Defaults & Email Status:** Review whether a default outgoing Email Account is active. Even if email is unavailable, ERPNext in-app notifications continue to work as a fallback.
5. **Role Permissions:**
   - Default `HR Manager`: full access across all actions.
   - Default `HR User`: Create, Edit, Import, Copy, Preview, Reports enabled; Approve, Delete, Modify Preview, Export, History, Retry disabled until granted.
   - Customize individual permissions per role directly in the Role Permissions matrix.
6. **Company & Branch Scoping:** Use ERPNext's standard **User Permission** DocType to restrict any HR user to specific `Company` and/or `Branch` values. All backend APIs, lists, reports, exports, and audit queries enforce these restrictions automatically.
