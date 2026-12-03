from importlib.metadata import version as _version

project = "pbl-exp"
author = "Qian Chu"
release = _version("pbl-exp")
version = ".".join(release.split(".")[:2])
html_title = f"Predictive Brain Lab Experiment Helpers v{release}"

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.intersphinx",
    "numpydoc",
]
autosummary_generate = True
numpydoc_show_class_members = True
numpydoc_class_members_toctree = False
templates_path = ["_templates"]

html_theme = "pydata_sphinx_theme"
html_theme_options = {
    "github_url": "https://github.com/ncc-brain/pbl-exp",
    "navbar_align": "right",
    "show_toc_level": 2,
}

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
}

# Mock runtime-only dependencies so API documentation can build without
# hardware libraries or PsychoPy's graphics stack.
autodoc_mock_imports = ["cv2", "psychopy", "pupil_labs", "pylsl"]
