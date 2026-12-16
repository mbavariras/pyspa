import os
import sys

# make pyspa_val importable regardless of where pytest is invoked
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
