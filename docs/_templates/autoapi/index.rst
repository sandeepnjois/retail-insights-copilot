Python API
==========

Generated from the source on every docs build by `sphinx-autoapi <https://sphinx-autoapi.readthedocs.io>`_.
The code is read, not imported, so every module is listed, including the services that need Postgres, Redis
or MLflow to run.

How to read it:

* Each module page starts with the module docstring: the "why" and the data flow. Start there.
* ``[source]`` next to an object opens its highlighted source.
* Undocumented public names are listed too, so the reference is complete; their docstring is the next one to
  write (see :doc:`/contributing/documentation`).
* For an overview of what lives where, see :doc:`/architecture/backend`.

.. toctree::
   :titlesonly:
   :maxdepth: 1

   {% for page in pages|selectattr("is_top_level_object") %}
   {{ page.include_path }}
   {% endfor %}
