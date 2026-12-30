"""The exporter: a process of its own that writes a community's audit entries
to a file for its superadmin.

It runs without the app's settings or ``SECRET_KEY``, so nothing here imports
``app.core.config``, the models or the services.
"""
