"""Environment variables: CV_STITCH_* names, with the old RESUME_ADJUSTER_* names still read as a fallback."""
import os


def getenv(name, default=None):
    """getenv("TECTONIC") reads CV_STITCH_TECTONIC, else the deprecated RESUME_ADJUSTER_TECTONIC."""
    return os.environ.get("CV_STITCH_" + name) or os.environ.get("RESUME_ADJUSTER_" + name) or default
