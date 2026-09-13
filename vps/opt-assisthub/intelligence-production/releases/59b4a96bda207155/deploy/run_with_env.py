"""Minimal secret-file loader; paths are explicit, credentials never printed."""
import os,pathlib,shlex,sys
paths,command=sys.argv[1:sys.argv.index('--')],sys.argv[sys.argv.index('--')+1:]
for path in paths:
    for token in shlex.split(pathlib.Path(path).read_text(),comments=True):
        if '=' in token:
            key,value=token.split('=',1);os.environ[key]=value
os.execvpe(command[0],command,os.environ)
