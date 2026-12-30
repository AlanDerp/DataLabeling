import argparse
import getpass
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
from urllib.parse import parse_qs,urlsplit

from .store import Store,Fault,require
from . import views

HERE=Path(__file__).parent / "client"
STATIC={'/':('client.html','text/html; charset=utf-8'),'/native.js':('native.js','text/javascript'),'/app.js':('app.js','text/javascript'),'/app.css':('app.css','text/css')}
STATIC['/accounts.js'] = ('accounts.js','text/javascript')


class Handler(BaseHTTPRequestHandler):
    def send(self,code,data,mime='application/json',cookie=None):
        data=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        for k,v in [('Content-Type',mime),('Content-Length',str(len(data))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),('Content-Security-Policy',"default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; object-src 'none'")]:
            self.send_header(k,v)
        if cookie is not None:
            secure='; Secure' if self.server.secure else ''
            self.send_header('Set-Cookie','sid='+cookie+'; Path=/; HttpOnly; SameSite=Strict'+secure)
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        path=urlsplit(self.path)
        if self.command=='GET' and path.path in STATIC:
            f,m=STATIC[path.path]
            return self.send(200,(HERE/f).read_bytes(),m)
        post=self.command=='POST';d={}
        s=self.server.store
        cookie=SimpleCookie();cookie.load(self.headers.get('Cookie',''))
        token=cookie['sid'].value if 'sid' in cookie else ''
        parts=path.path.strip('/').split('/')
        studio=len(parts)==4 and parts[:2]==['api','packs'] and parts[3]=='studio'
        if studio:
            from . import native
            with s.db() as db:
                u=s.identity(db,token)
                p=s.pack(db,u,parts[2])
                require(u['role']=='annotator' and p['state'] in ('draft','rejected'),403,'工作台已锁定或任务权限变更')
                grant=db.execute("SELECT max(rowid) FROM events WHERE pack=? AND action IN ('assign','reject','import')",(p['id'],)).fetchone()[0]
        if post:
            require(self.headers.get('Content-Type','').split(';')[0]=='application/json',415,'需要 JSON')
            length=int(self.headers.get('Content-Length','0'))
            require(0<length<=(90*1024*1024 if studio else 65536),413,'请求过大或为空')
            d=json.loads(self.rfile.read(length))
            require(isinstance(d,dict),400,'请求格式错误')
        if post and path.path=='/api/login':
            return self.send(200,{},cookie=s.login(d['name'],d['password']))
        if studio:
            command=d if post else {'type':'screen'}
            require(command.get('type') in ('screen','input','text','save','reload','reference','attach'),400,'未知输入')
            blob=native.request(s,p['id'],token,command,grant)
            return self.send(200,blob,'image/jpeg' if command['type']=='screen' else 'application/octet-stream')
        with s.db(post) as db:
            u=s.identity(db,token);role=u['role']
            if post and path.path=='/api/logout':
                db.execute('DELETE FROM sessions WHERE token=?',(s.digest(token),))
                out={}
            elif path.path=='/api/accounts':
                require(role=='admin',403,'需要管理员权限')
                if post:
                    if d.get('action')=='create':
                        s.create_account(db,u['name'],d['name'],d['role'],d['password'])
                    elif d.get('action')=='update':
                        s.update_account(db,u['name'],d['name'],d['role'],d['enabled'],d['revision'])
                    else:
                        raise Fault(400,'未知账号操作')
                out={'accounts':s.directory(db)}
            elif not post and path.path=='/api/tasks':
                sql='SELECT * FROM packs'
                args=()
                if role!='admin':
                    sql+=' WHERE '+role+'=?';args=(u['name'],)
                    if role=='reviewer':sql+=' AND version>0'
                out={'user':u,'packs':[dict(x) for x in db.execute(sql,args)]}
            else:
                parts=path.path.strip('/').split('/')
                require(len(parts) in (3,4) and parts[:2]==['api','packs'],404,'路径不存在')
                p=s.pack(db,u,parts[2]);pid=p['id']
                require(role!='reviewer' or p['version']>0,403,'还没有已提交版本')
                if post and len(parts)==3:
                    require(d.get('action')!='mark',400,'请在标注工作台保存修改')
                    out=s.mutate(db,u,p,d)
                elif not post and len(parts)==3:
                    out=dict(p)
                    if role!='admin':
                        out.update(frames=[x[0] for x in db.execute('SELECT id FROM frames WHERE pack=? ORDER BY id',(pid,))],views=s.views(pid),frameViews={f[0]:list(views.CLOUD)+[c for c in views.cameras(s.root/pid) if (s.root/pid/c/(f[0]+'.png')).is_file()] for f in db.execute('SELECT id FROM frames WHERE pack=?',(pid,))},classes=views.classes(s.root/pid),
                                   history=[dict(x,detail=json.loads(x['detail'])) for x in db.execute('SELECT * FROM events WHERE pack=? ORDER BY rowid',(pid,))])
                elif not post and parts[3:]==['feedback']:
                    require(role!='admin',403,'无权查看验收截图')
                    version=int(parse_qs(path.query)['version'][0])
                    row=db.execute('SELECT jpeg FROM review_screens WHERE pack=? AND version=?',(pid,version)).fetchone()
                    require(row,404,'该版本没有验收截图')
                    return self.send(200,row[0],'image/jpeg')
                elif not post and parts[3:]==['image']:
                    require(role!='admin',403,'未授权查看原始业务视图')
                    q=parse_qs(path.query);frame=q['frame'][0];view=q['view'][0]
                    version=int(q['version'][0]) if 'version' in q else (p['version'] if role=='reviewer' else None)
                    require(view in s.views(pid),400,'视图不存在')
                    data=views.image_bytes(s.root/pid,frame,view,s.labels(db,p,frame,version))
                    return self.send(200,data,'image/jpeg')
                else:raise Fault(404,'路径不存在')
        self.send(200,out,cookie='' if path.path=='/api/logout' else None)

    def handle_request(self):
        try:self.dispatch()
        except Fault as exc:self.send(exc.status,{'error':str(exc)})
        except (ValueError,TypeError,KeyError,IndexError,AttributeError):self.send(400,{'error':'请求参数或选区无效'})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception:
            self.log_error('request failed')
            self.send(500,{'error':'服务器处理失败'})
    do_GET=handle_request
    do_POST=handle_request


def main():
    os.umask(0o077)
    cli=argparse.ArgumentParser();cli.add_argument('--data',required=True,type=Path)
    sub=cli.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('user');a.add_argument('name');a.add_argument('role',choices=['annotator','admin','reviewer'])
    a=sub.add_parser('disable');a.add_argument('name')
    a=sub.add_parser('import');a.add_argument('source',type=Path);a.add_argument('title');a.add_argument('annotator');a.add_argument('reviewer')
    a.add_argument('--session', help='采集 ZIP 中的会话清单路径')
    a=sub.add_parser('serve');a.add_argument('--host',default='127.0.0.1');a.add_argument('--port',type=int,default=8767);a.add_argument('--cert');a.add_argument('--key')
    args=cli.parse_args();s=Store(args.data)
    if args.cmd=='user':s.user(args.name,args.role,getpass.getpass('新密码（至少12字符）: '))
    elif args.cmd=='disable':
        with s.db(True) as db:
            account=next((a for a in s.directory(db) if a['name']==args.name),None)
            require(account,404,'账号不存在')
            s.update_account(db,'server',args.name,account['role'],False,account['revision'])
    elif args.cmd=='import':print(s.ingest(args.source,args.title,args.annotator,args.reviewer,args.session))
    else:
        if bool(args.cert)!=bool(args.key) or (args.host not in ('127.0.0.1','localhost') and not args.cert):
            cli.error('内网监听需要 --cert 和 --key')
        server=ThreadingHTTPServer((args.host,args.port),Handler);server.store=s;server.secure=bool(args.cert)
        if args.cert:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(args.cert,args.key)
            server.socket=ctx.wrap_socket(server.socket,server_side=True)
        print('Cargo Central:',server.server_address,flush=True);server.serve_forever()


if __name__=='__main__':main()
