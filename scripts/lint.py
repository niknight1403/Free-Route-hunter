import py_compile, pathlib, sys
ok=True
for p in pathlib.Path('.').rglob('*.py'):
  if '.cline' in str(p): continue
  try: py_compile.compile(str(p), doraise=True)
  except Exception as e: print(e); ok=False
print('lint ok' if ok else 'lint fail')
sys.exit(0 if ok else 1)
