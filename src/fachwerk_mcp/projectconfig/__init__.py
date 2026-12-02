# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The settings of a project that the model can read and propose and that only the user confirms.

`keys` says which settings a proposal may name and checks their values, `store` reads and writes the settings file of a project (outside the project folder),
`proposals` keeps the proposals, `service` ties them together (propose, approve, reject, audit), `effective` shows what is in force and what is still open, and
`first_use` asks the user, once per project, how the write gate should check.
"""
