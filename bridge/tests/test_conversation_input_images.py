"""4 harness の架空の入力記録と bridge の保存画像。実サービスを使わない。"""
import base64
import hashlib
import io
import json
import shlex
from pathlib import Path

import pytest
from PIL import Image

from test_conversation_providers import row, page, line, claude, dsh, make_db
from test_conversation_queued import queued
from conversation_history import open_reader
from conversation_preview import ReferenceStore, PreviewUnavailable


def png():
    out=io.BytesIO();Image.new('RGB',(640,400),'#548eae').save(out,'PNG');return out.getvalue()


def url():return 'data:image/png;base64,'+base64.b64encode(png()).decode()


def codex(content):
    return dict(type='response_item',payload=dict(type='message',role='user',content=content))


def decorate(r):
    store=ReferenceStore();result=page(r)
    with open_reader(r) as reader:store.decorate_all(r,reader,result['events'])
    return store,result['events']


@pytest.mark.parametrize('program',['claude-code','codex','dsh','hermes'])
def test_native_input_image_uses_a_record_bound_reference(tmp_path,program):
    text=dict(type='text',text='この画像を確認してください。')
    if program=='claude-code':
        path=tmp_path/'claude.jsonl'
        path.write_bytes(line(claude('user',[text,dict(type='image',source=dict(type='base64',media_type='image/png',data=base64.b64encode(png()).decode()))],cwd=str(tmp_path))))
    elif program=='codex':
        path=tmp_path/'codex.jsonl'
        path.write_bytes(line(dict(type='session_meta',payload=dict(cwd=str(tmp_path))))+
                         line(codex([text,dict(type='input_image',image_url=url())])))
    elif program=='dsh':
        path=tmp_path/'sessions'/'project'/'fixture-session'/'session.v4.jsonl'
        path.parent.mkdir(parents=True)
        digest=hashlib.sha256(png()).hexdigest()
        image=tmp_path/'attachments'/'v1'/'objects'/digest[:2]/digest
        image.parent.mkdir(parents=True);image.write_bytes(png())
        content=[text,dict(type='image',attachment=dict(attachmentId='sha256:'+digest,mediaType='image/png',width=640,height=400,bytes=len(png())))]
        path.write_bytes(line(dict(type='session',version=4,id='fixture-session',cwd=str(tmp_path)))+
                         line(dsh('user/message',dict(source=dict(kind='user'),content=content))))
    else:
        path=tmp_path/'state.db';db=make_db(path)
        content='\x00json:'+json.dumps([text,dict(type='image_url',image_url=dict(url=url()))])
        db.execute("INSERT INTO messages(session_id,role,content,timestamp) VALUES('fixture-session','user',?,1)",(content,));db.commit();db.close()
    r=row(path,program);store,events=decorate(r)
    images=[e for e in events if e.get('input_images')]
    assert len(images)==1
    ref=images[0]['references'][0]
    assert ref['input_image'] and ref['kind']=='image'
    assert ref['input_image_slot']==1
    assert ref['label']=='Input image 1.png'
    assert url() not in json.dumps(events)
    result=store.read(ref['id'],r)
    assert result['label']=='Input image 1.png'
    assert result['kind']=='image' and (result['width'],result['height'])==(640,400)
    thumb=store.read(ref['id'],r,thumbnail=True)
    assert Image.open(io.BytesIO(base64.b64decode(thumb['data']))).size==(320,200)
    with pytest.raises(PreviewUnavailable):store.read(ref['id'],r,reveal=True)
    with pytest.raises(PreviewUnavailable):store.read(ref['id'],dict(r,history_session_id='other'))
    if program=='dsh':
        image.write_bytes(b'changed')
        with pytest.raises(PreviewUnavailable):store.read(ref['id'],r)


@pytest.mark.parametrize('image_first',[False,True])
def test_consumed_claude_image_has_desktop_and_mobile_previews(tmp_path,image_first):
    path=tmp_path/'claude.jsonl'
    attachment=dict(type='image',source=dict(type='base64',media_type='image/png',
                                            data=base64.b64encode(png()).decode()))
    content=[dict(type='text',text='画像を見てください。'),attachment]
    if image_first:content.reverse()
    path.write_bytes(line(claude('user','Initial message',cwd=str(tmp_path)))+
                     line(queued(content,imagePasteIds=[1])))
    binding=row(path,'claude-code')
    store,events=decorate(binding)
    event=events[-1]
    assert event['text']=='画像を見てください。'
    assert event['id'].endswith(':'+str(int(image_first)))
    ref,=event['references']
    assert ref['input_image'] and ref['input_image_slot']==1
    assert base64.b64encode(png()).decode() not in json.dumps(events)
    for mobile in (False,True):
        result=store.read(ref['id'],binding,thumbnail=True,mobile=mobile)
        assert result['kind']=='image'
        assert Image.open(io.BytesIO(base64.b64decode(result['data']))).size==(320,200)


@pytest.mark.parametrize('saving',['mobile','clipboard'])
def test_only_images_saved_by_this_bridge_get_text_path_references(tmp_path,monkeypatch,saving):
    workspace=tmp_path/"workspace 'quoted";workspace.mkdir()
    if saving=='mobile':
        from mobile_image import save_image
        saved=save_image(str(workspace),base64.b64encode(png()).decode())
    else:
        import orrery_backend as backend
        monkeypatch.setenv('ORRERY_CLIPBOARD_DIR',str(workspace/'clipboard'))
        saved=backend.save_clipboard_image(png())
    arbitrary=Path(saved).parent/'arbitrary.png';arbitrary.write_bytes(png())
    content=[dict(type='input_text',text="確認 [image: "+shlex.quote(saved)+"] "+shlex.quote(str(arbitrary)))]
    path=tmp_path/'codex.jsonl'
    path.write_bytes(line(dict(type='session_meta',payload=dict(cwd=str(tmp_path))))+line(codex(content)))
    r=row(path,'codex');store,events=decorate(r)
    refs=events[0]['references'];assert len(refs)==1
    assert store.read(refs[0]['id'],r)['kind']=='image'
    # 再起動前の登録は復元しない。既存 ref でも、登録の無い path は読まない。
    import conversation_images
    monkeypatch.setattr(conversation_images,'_saved',{})
    with pytest.raises(PreviewUnavailable):store.read(refs[0]['id'],r)
    assert not decorate(r)[1][0].get('references')


@pytest.mark.parametrize('program',['claude-code','codex','dsh','hermes'])
def test_composer_attachments_are_record_bound_and_hidden_from_body(tmp_path,program):
    from mobile_file import save_file
    from mobile_image import save_image
    workspace=(tmp_path/"Quoted work 'file'").resolve()
    workspace.mkdir()
    image_path=Path(save_image(workspace,base64.b64encode(png()).decode(),label='比較.png'))
    file_path=Path(save_file(workspace,{'format':'md','data':base64.b64encode(b'# Notes').decode()},label='notes.md'))
    prefix='@' if program=='claude-code' else ''
    sent='Compare these.\n\n'+'\n'.join(prefix+'./'+str(p.relative_to(workspace)) for p in (image_path,file_path))
    path=tmp_path/('state.db' if program=='hermes' else 'history.jsonl')
    if program=='claude-code':
        path.write_bytes(line(claude('user',sent,cwd=str(workspace))))
    elif program=='codex':
        path.write_bytes(line(dict(type='session_meta',payload=dict(cwd=str(workspace))))+
                         line(codex([dict(type='input_text',text=sent)])))
    elif program=='dsh':
        path.write_bytes(line(dict(type='session',version=4,id='fixture-session',cwd=str(workspace)))+
                         line(dsh('user/message',dict(source=dict(kind='user'),content=[dict(type='text',text=sent)]))))
    else:
        db=make_db(path)
        db.execute("UPDATE sessions SET cwd=? WHERE id='fixture-session'",(str(workspace),))
        db.execute("INSERT INTO messages(session_id,role,content,timestamp) VALUES('fixture-session','user',?,1)",(sent,))
        db.commit();db.close()
    binding=row(path,program)
    store,events=decorate(binding)
    event,=events
    assert event['text']==sent and event['input_display_text']=='Compare these.'
    picture,document=event['references']
    assert picture['label']=='比較.png' and picture['input_image']
    assert document['label']=='notes.md' and document['kind']=='file'
    for mobile in [False,True]:
        assert store.read(picture['id'],binding,thumbnail=True,mobile=mobile)['kind']=='image'
    assert store.read(document['id'],binding)['text']=='# Notes'
    image_path.write_bytes(b'replaced')
    with pytest.raises(PreviewUnavailable):store.read(picture['id'],binding)


@pytest.mark.parametrize('mobile',[False,True])
def test_attached_video_uses_private_media_grant(tmp_path,mobile,monkeypatch):
    from mobile_file import save_file
    workspace=tmp_path/'sample work'
    workspace.mkdir()
    def attach(data):
        saved=Path(save_file(workspace,dict(format='mp4',data=base64.b64encode(data).decode()),label='clip.mp4'))
        sent=('Check [file: '+shlex.quote(str(saved))+']' if mobile else
              'Check\n\n./'+str(saved.relative_to(workspace)))
        path=tmp_path/'history.jsonl'
        path.write_bytes(line(claude('user',sent,cwd=str(workspace))))
        binding=row(path,'claude-code')
        store,events=decorate(binding)
        ref,=events[0]['references']
        return store,ref['id'],binding,saved

    data=b'\0\0\0\x18ftypmp42'+bytes(3*1024*1024)
    store,ref,binding,saved=attach(data)
    for options in [dict(thumbnail=True),dict(raw_image=True),dict(reveal=True)]:
        with pytest.raises(PreviewUnavailable):store.read(ref,binding,mobile=mobile,**options)
    assert not store.document_media
    result=store.read(ref,binding,mobile=mobile)
    assert result['kind']=='video' and result['mime']=='video/mp4' and result['label']=='clip.mp4'
    assert 'document_path' not in result and str(workspace) not in json.dumps(result)
    token=result['media']
    grant=store.open_phone_media(token,binding) if mobile else store.media_context(token)
    assert grant.path==saved and (grant.origin is not None)==mobile
    monkeypatch.setattr('conversation_preview.MAX_VIDEO',len(data)-1)
    with pytest.raises(PreviewUnavailable,match='preview_too_large'):store.read(ref,binding,mobile=mobile)
    saved.write_bytes(b'replaced')
    with pytest.raises(PreviewUnavailable,match='reference_expired'):store.read(ref,binding,mobile=mobile)
    store,ref,binding,_=attach(b'wrong format')
    with pytest.raises(PreviewUnavailable,match='preview_type_denied'):store.read(ref,binding,mobile=mobile)


@pytest.mark.parametrize('program',['claude-code','codex'])
def test_the_notes_in_a_sent_file_take_the_place_of_the_sentence_for_the_agent(tmp_path,program):
    from mobile_file import save_file
    workspace=tmp_path.resolve()
    notes='Document notes\nFile: "docs/plan.md"\n\nNote 1:\nQuote: "First line"\nInstruction: "確認して"\n'
    saved=Path(save_file(workspace,{'format':'txt','data':base64.b64encode(notes.encode()).decode()},
                         label='orrery-document-notes.txt'))
    claude_code=program=='claude-code'
    sent=('Read the attached document review notes and follow each instruction in order: '
          +'@'*claude_code+'./'+str(saved.relative_to(workspace))+' '*claude_code)
    path=tmp_path/'history.jsonl'
    path.write_bytes(line(claude('user',sent,cwd=str(workspace))) if claude_code else
                     line(dict(type='session_meta',payload=dict(cwd=str(workspace))))+
                     line(codex([dict(type='input_text',text=sent)])))
    binding=row(path,program)
    event,=decorate(binding)[1]
    assert event['text'].rstrip()==sent.rstrip() and event['input_display_text']==notes
    # It is no file of the person's own, so it gets no chip to press.
    assert 'references' not in event
    saved.unlink()
    event,=decorate(binding)[1]
    assert event['text'].rstrip()==sent.rstrip() and 'input_display_text' not in event


def test_recorded_notes_require_the_original_private_attachment(tmp_path,monkeypatch):
    from mobile_file import save_file
    from conversation_preview import MAX_TEXT
    root=tmp_path.resolve()
    other=root/'other';other.mkdir()
    notes='Document notes\nFile: "book.md"\n\nNote 1:\nQuote: "A"\nInstruction: "B"\n'
    saved=Path(save_file(root,{'format':'txt','data':base64.b64encode(notes.encode()).decode()},
                         label='orrery-document-notes.txt'))
    relative='./'+str(saved.relative_to(root))
    sent='Read the attached document review notes and follow each instruction in order: '+relative
    path=root/'history.jsonl'
    path.write_bytes(line(claude('user',sent,cwd=str(other))))
    binding=row(path,'claude-code')
    store=ReferenceStore()
    def recorded():
        event,=page(binding)['events']
        with open_reader(binding) as reader:store.decorate_all(binding,reader,[event])
        assert event['text']==sent and 'references' not in event
        return event.get('input_display_text')
    store.remember_upload('OtherAgent',relative,saved)
    assert recorded() is None
    store.remember_upload(binding['name'],relative,saved)
    assert recorded()==notes
    saved.chmod(0o644)
    assert recorded() is None
    saved.chmod(0o600)
    saved.write_text(notes+'x'*MAX_TEXT)
    assert recorded() is None
    saved.write_text('Arbitrary attachment text')
    assert recorded() is None
    saved.write_text(notes)
    read=store.read_file
    def changed(path):
        result=read(path)
        path.write_text('Changed during the read')
        return result
    monkeypatch.setattr(store,'read_file',changed)
    assert recorded() is None


@pytest.mark.parametrize('program',['claude-code','codex'])
def test_recorded_pin_packet_keeps_overall_and_individual_attachments(tmp_path,program):
    from mobile_file import save_file
    from mobile_image import save_image
    root=tmp_path.resolve()
    def picture(label):
        return Path(save_image(root,base64.b64encode(png()).decode(),label=label))
    def file(label,text):
        return Path(save_file(root,{'format':'txt','data':base64.b64encode(text.encode()).decode()},label=label))
    def marker(kind,path):
        return f"[{kind}: './{path.relative_to(root)}']"
    overall=picture('overview.png')
    individual=picture('detail.png')
    plain=file('draft.txt','Keep the original')
    body=(f'Overall: "Check" | Overall attachments: "overview.png ({overall.name})", "draft.txt ({plain.name})"'
          ' | Note 1: File: "guide.md" | Heading: "Start" | Quote: "First" | Around: "Here"'
          f' | Instruction: "Edit" | Attachments: "detail.png ({individual.name})"'
          ' | Note 2: File: "map.md" | Quote: "'+'x'*4100+'" | Instruction: "Check \\u007c again"')
    packet=file('orrery-document-notes.txt',body)
    sent=' '.join(['Document notes:',marker('file',packet),marker('image',overall),marker('file',plain),marker('image',individual)])
    path=root/'history.jsonl'
    path.write_bytes(line(claude('user',sent,cwd=str(root))) if program=='claude-code' else
                     line(dict(type='session_meta',payload=dict(cwd=str(root))))+
                     line(codex([dict(type='input_text',text=sent)])))
    binding=row(path,program)
    store,(event,)=decorate(binding)
    assert event['text']==sent and event['input_display_text']==body and event['input_images']
    refs=event['references']
    assert [r['label'] for r in refs]==['overview.png','draft.txt','detail.png']
    for image in (refs[0],refs[2]):
        assert image['input_image'] and store.read(image['id'],binding,thumbnail=True)['kind']=='image'
    assert store.read(refs[1]['id'],binding)['text']=='Keep the original'
    # Even a well-formed packet cannot substitute references from a different send.
    packet.write_text(body.replace(individual.name,'0'*32+'.png'))
    event,=decorate(binding)[1]
    assert event['input_display_text']=='Document notes:'
    assert [r['label'] for r in event['references']]==['orrery-document-notes.txt','overview.png','draft.txt','detail.png']
    packet.unlink()
    event,=decorate(binding)[1]
    assert event['input_display_text']=='Document notes: '+marker('file',packet)
    assert [r['label'] for r in event['references']]==['overview.png','draft.txt','detail.png']


def test_only_a_complete_local_generated_pin_file_replaces_its_chip(tmp_path):
    from mobile_file import save_file
    from conversation_preview import MAX_TEXT
    root=tmp_path.resolve()
    name='orrery-document-notes.txt'
    body='Note 1: File: "draft.md" | Quote: "'+'あ'*1500+'" | Instruction: "Shorten"'
    packet=Path(save_file(root,{'format':'txt','data':base64.b64encode(body.encode()).decode()},label=name))
    label=packet.with_name(packet.name+'.label')
    marker=f"[file: './{packet.relative_to(root)}']"
    wire='Document notes: '+marker
    path=root/'history.jsonl'
    path.write_bytes(line(claude('user',wire,cwd=str(root))))
    binding=row(path,'claude-code')
    def recorded(text=wire,**extra):
        event,=page(binding)['events']
        event.update(text=text,**extra)
        with open_reader(binding) as reader:ReferenceStore().decorate_all(binding,reader,[event])
        assert event['text']==text
        return event
    event=recorded()
    assert event['input_display_text']==body and 'references' not in event
    for text,caption in [('See '+wire,'See Document notes:'),('Document notes: '+f"[file: '{packet}']",'Document notes:')]:
        event=recorded(text)
        assert event['input_display_text']==caption and event['references'][0]['label']==name
    for options in ({'truncated':True},{'role':'assistant'}):
        assert 'input_display_text' not in recorded(**options)
    label.write_text('personal.txt')
    event=recorded()
    assert event['input_display_text']=='Document notes:' and event['references'][0]['label']=='personal.txt'
    label.write_text(name)
    for bad in ('Ordinary text',body.replace('あ'*1500,'Hi'),body+' | other',body+' | Note 3: File: "x" | Quote: "y"',
                body+'x'*MAX_TEXT,body.replace('Quote: ','Unknown: ')):
        packet.write_text(bad)
        event=recorded()
        assert event['input_display_text']=='Document notes:' and event['references'][0]['label']==name
    packet.write_text(body)
    packet.chmod(0o644)
    event=recorded()
    assert 'input_display_text' not in event and 'references' not in event
    packet.chmod(0o600)
    label.unlink()
    event=recorded()
    assert event['input_display_text']=='Document notes:' and event['references'][0]['kind']=='file'


def test_attachment_trailer_keeps_arbitrary_text_and_rejects_symlinks(tmp_path):
    from conversation_preview import attachment_trailer
    from mobile_image import save_image
    workspace=(tmp_path/"My owner's workspace").resolve();workspace.mkdir()
    path=Path(save_image(workspace,base64.b64encode(png()).decode()))
    relative='./'+str(path.relative_to(workspace))
    phone="Check [image: "+("'"+str(path).replace("'","'\\''")+"'")+"]"
    body,images=attachment_trailer(phone,workspace)
    assert body=='Check' and images[0]['path']==str(path)
    for sample in ['Use this path in the example '+relative, 'Quote:\n> '+relative, 'Next to '+relative+' and compare.']:
        assert attachment_trailer(sample,workspace)==(sample,[])
    outside=tmp_path/'outside.png';outside.write_bytes(png())
    path.unlink();path.symlink_to(outside)
    assert attachment_trailer(relative,workspace)==(relative,[])


def test_recent_composer_upload_can_be_admitted_without_native_cwd(tmp_path):
    from mobile_image import save_image
    workspace=tmp_path.resolve()
    image_path=Path(save_image(workspace,base64.b64encode(png()).decode()))
    relative='./'+str(image_path.relative_to(workspace))
    path=tmp_path/'history.jsonl'
    path.write_bytes(line(claude('user',relative,cwd=None)))
    binding=dict(row(path,'claude-code'),name='Fixture')
    store=ReferenceStore()
    store.remember_upload('AnotherFixture',relative,image_path)
    def records():
        result=page(binding)['events']
        with open_reader(binding) as reader:store.decorate_all(binding,reader,result)
        return result[0]
    assert 'references' not in records()
    store.remember_upload('Fixture',relative,image_path)
    event=records()
    assert event['input_display_text']==''
    assert store.read(event['references'][0]['id'],binding,thumbnail=True)['kind']=='image'


def test_replaced_saved_image_is_no_longer_an_input_reference(tmp_path):
    from mobile_image import save_image
    saved=save_image(str(tmp_path),base64.b64encode(png()).decode())
    path=tmp_path/'codex.jsonl'
    path.write_bytes(line(dict(type='session_meta',payload=dict(cwd=str(tmp_path))))+
                     line(codex([dict(type='input_text',text=saved)])))
    r=row(path,'codex');store,events=decorate(r);ref=events[0]['references'][0]['id']
    replacement=tmp_path/'replacement.png';replacement.write_bytes(png());replacement.replace(saved)
    with pytest.raises(PreviewUnavailable):store.read(ref,r)
    assert not decorate(r)[1][0].get('references')


@pytest.mark.parametrize('program',['codex','claude-code'])
def test_home_workspace_resolves_only_staged_attachments(tmp_path,monkeypatch,program):
    from conversation_preview import attachment_root_path, attachment_trailer, root_path
    from mobile_file import save_file
    from mobile_image import save_image
    home=(tmp_path/'home');home.mkdir();home=home.resolve()
    monkeypatch.setattr(Path,'home',lambda:home)
    assert root_path(str(home)) is None and attachment_root_path(str(home))==home
    image_path=Path(save_image(home,base64.b64encode(png()).decode(),label='home.png'))
    file_path=Path(save_file(home,{'format':'md','data':base64.b64encode(b'# Home').decode()},label='home.md'))
    prefix='@' if program=='claude-code' else ''
    sent='From home.\n\n'+'\n'.join(prefix+'./'+str(p.relative_to(home)) for p in (image_path,file_path))
    path=tmp_path/'history.jsonl'
    if program=='codex':
        path.write_bytes(line(dict(type='session_meta',payload=dict(cwd=str(home))))+
                         line(codex([dict(type='input_text',text=sent)])))
    else:
        path.write_bytes(line(claude('user',sent,cwd=str(home))))
    binding=row(path,program)
    # The upload cache is empty: only the bound transcript's $HOME workspace
    # (resolved narrowly for attachments) can admit these trailers.
    store,events=decorate(binding)
    event,=events
    assert event['text']==sent and event['input_display_text']=='From home.'
    picture,document=event['references']
    assert store.read(picture['id'],binding,thumbnail=True)['kind']=='image'
    assert store.read(document['id'],binding)['text']=='# Home'
    # Arbitrary files in $HOME stay outside general previews.
    secret=home/'secret.txt';secret.write_text('private')
    notes=home/'notes.md';notes.write_text('# Private note')
    for value in (str(secret),str(notes)):
        with pytest.raises(PreviewUnavailable) as denied:store.policy(value,None)
        assert str(denied.value)=='preview_path_denied'
    # A composer-shaped name outside .orrery-input-* is still not an attachment.
    stray=home/('f'*32+'.png');stray.write_bytes(png())
    assert attachment_trailer('./'+stray.name,home)==('./'+stray.name,[])


def test_remote_urls_arbitrary_paths_and_oversized_embedded_images_are_not_loaded(tmp_path):
    arbitrary=tmp_path/'arbitrary.png';arbitrary.write_bytes(png())
    content=[dict(type='input_text',text=str(arbitrary)),
             dict(type='input_image',image_url='https://example.test/private.png')]
    path=tmp_path/'codex.jsonl'
    header=line(dict(type='session_meta',payload=dict(cwd=str(tmp_path))))
    path.write_bytes(header+line(codex(content)))
    assert not decorate(row(path,'codex'))[1][0].get('references')
    # 既存の 1 MiB record 制限を維持する。
    path.write_bytes(header+line(codex([dict(type='input_text',text='Keep this visible.'),
                                        dict(type='input_image',image_url='data:image/png;base64,'+'A'*(1024*1024))])))
    events=decorate(row(path,'codex'))[1]
    assert events[0]['text']=='Keep this visible.\n[image attachment]'
    assert not events[0].get('references')


def test_claude_keeps_attachment_slots_and_caps_references_on_the_text_block(tmp_path):
    encoded=base64.b64encode(png()).decode()
    image=dict(type='image',source=dict(type='base64',media_type='image/png',data=encoded))
    unsupported=dict(type='image',source=dict(type='url',url='https://example.test/remote.png'))
    text=dict(type='text',text='[Image #1] [Image #2] Compare these fixtures.')
    path=tmp_path/'claude.jsonl'
    path.write_bytes(line(claude('user',[unsupported,text,*([image]*9)],cwd=str(tmp_path))))
    store, events=decorate(row(path,'claude-code'))
    assert len(events)==1
    event=events[0]
    assert event['id'].endswith(':1') and len(event['input_image_aliases'])==10
    assert event['input_image_count']==10
    assert event['input_image_marker']=='prefix'
    assert event['text']==text['text']
    assert [ref['input_image_slot'] for ref in event['references']]==list(range(2,10))
    assert store.read(event['references'][0]['id'],row(path,'claude-code'),thumbnail=True)['kind']=='image'
