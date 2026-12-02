## ADDED Requirements

### Requirement: Plan stick delivery separately from executing it
The host SHALL produce a versioned delivery plan for a selected stick and format set, naming the stick and database hashes it was planned against, every operation with its expected result hash, and an install order with databases last. An executor next to the stick SHALL carry out the plan and report a result per operation.

#### Scenario: Stick changed after planning
- **WHEN** the stick database hash differs from the one the plan names
- **THEN** the executor installs nothing and reports the mismatch

#### Scenario: Interrupted execution
- **WHEN** execution stops before databases are installed
- **THEN** the stick keeps its previous library and a new plan reuses files already staged or installed

#### Scenario: Corrupt staged file
- **WHEN** a staged file does not match its expected hash
- **THEN** no database is installed and the file is reported

### Requirement: Record operator actions as runs
Every refresh, build, review, approval, preview and delivery SHALL be a run with an identifier, an append-only event log and a versioned final report readable by every client. A run SHALL not wait on an operator decision; a decision starts a new run bound to the hashes the previous run recorded.

#### Scenario: Client disconnects
- **WHEN** the client that started a run disconnects
- **THEN** the run continues and its progress and report are available to any client later

### Requirement: Serve a tailnet-only control plane
The control plane SHALL listen only on localhost, be published through Tailscale Serve, and authorize requests by Tailscale identity. It SHALL start work only through the named units it is permitted to start.

#### Scenario: Resumed download
- **WHEN** an executor requests a blob with an HTTP range after a dropped connection
- **THEN** the control plane returns the remaining bytes of the content-addressed file

### Requirement: Deliver from a desktop or Android app
The app SHALL run on Linux desktop and Android, list attached sticks, and execute delivery plans against a stick on the same device, keeping a transfer running with the screen off.

#### Scenario: Stick on an Android phone
- **WHEN** all-files access is granted and a stick is attached
- **THEN** the app lists it and can deliver to it without SSH
