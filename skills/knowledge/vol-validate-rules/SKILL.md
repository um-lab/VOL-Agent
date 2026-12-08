# Film validation

Resolve defaults and inherited inputs before validation. Require a nonempty film with Shots in each Scene and unique entity, scene and shot IDs. Resolve entity, scene, image and predecessor references. Allow at most one incoming `follow` per Shot and keep it exclusive with `cut`. Check that dependencies are acyclic and that the configured routes support each Shot's duration.

Report structured errors with `phase`, `code`, `where`, `message` and an actionable `hint`. Story quality is reviewed separately.
