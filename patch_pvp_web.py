def edit(fn, pairs):
    s = open(fn, encoding="utf-8").read()
    for i, (old, new) in enumerate(pairs):
        if new in s:
            print(fn, i, "already done"); continue
        assert s.count(old) == 1, "%s #%d anchor count %d" % (fn, i, s.count(old))
        s = s.replace(old, new, 1)
        print(fn, i, "ok")
    open(fn, "w", encoding="utf-8").write(s)

edit("miniapp.py", [(
'''        print(f"uno init error: {e}")
''',
'''        print(f"uno init error: {e}")
    try:
        import pvp, miniapp as _self3
        pvp.register_web(flask_app, guard, _self3)
    except Exception as e:
        print(f"pvp web init error: {e}")
''')])

edit("miniapp_ui.html", [(
'''location.hash); return; } }catch(e){}
  if (!tg || !tg.initData){''',
'''location.hash); return; } }catch(e){}
  try{ const sp3=(tg&&tg.initDataUnsafe&&tg.initDataUnsafe.start_param)||""; if(sp3.indexOf("pvp")===0){ location.replace("/pvp"+(sp3.length>4?"?c="+encodeURIComponent(sp3.slice(4)):"")+location.hash); return; } }catch(e){}
  if (!tg || !tg.initData){''')])
