# connections/

Ian's other programs plug into Truly here (ADR-0018). Each app gets its own folder with one file in it:

    connections/spark_catcher/truly-connection.toml

Truly checks this folder every minute. A new or changed connection stays **off** until Ian turns it on in
the dashboard's Tools tab. How to write the file, and what the app has to do, is in
`docs/integrations/connecting-an-app-to-truly.md`.

The connection files themselves are not kept in GitHub: each one holds that app's secret.
