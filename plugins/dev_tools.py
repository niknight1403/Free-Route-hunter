"""Pure bounded development helpers. No code execution, filesystem or network."""
import ast
import hashlib
import difflib

def run(name,args):
    text=args.get('text')
    if not isinstance(text,str) or len(text)>16000:
        raise ValueError('invalid_dev_text')
    if name=='python_check':
        if set(args)!={'text'}: raise ValueError('invalid_arguments')
        try:
            ast.parse(text)
            return {'valid':True}
        except SyntaxError as e:
            return {'valid':False,'line':e.lineno,'column':e.offset}
        except (ValueError,RecursionError,MemoryError):
            return {'valid':False}
    if name=='sha256_text':
        if set(args)!={'text'}: raise ValueError('invalid_arguments')
        return {'sha256':hashlib.sha256(text.encode()).hexdigest()}
    if name=='text_diff':
        after=args.get('after')
        if set(args)!={'text','after'} or not isinstance(after,str) or len(after)>16000:
            raise ValueError('invalid_arguments')
        a,b=text.splitlines(),after.splitlines()
        if len(a)>500 or len(b)>500: raise ValueError('too_many_lines')
        delta='\n'.join(difflib.unified_diff(a,b,fromfile='before',tofile='after',lineterm=''))
        return {'diff':delta[:40000],'truncated':len(delta)>40000}
    raise ValueError('unknown_tool')
