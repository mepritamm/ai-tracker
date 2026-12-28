// Shared note composer for both terminal hosts.
(function(){
  'use strict';
  function make(tag, cls, text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;}
  function open(host, target){
    if(!host||!target||!target.sid||!target.tid)return null;
    var sid=target.sid,tid=target.tid,closed=false,pending=false,session=null;
    if(host.classList)host.classList.add('compose-host');
    if(host._composeClose)host._composeClose();
    var card=make('section','compose-card ui-card'),head=make('div','compose-head'),title=make('strong',null,'Compose'),close=make('button',null,'Close');
    card.setAttribute('data-kind','floating');
    close.type='button';head.appendChild(title);head.appendChild(close);card.appendChild(head);
    var input=make('textarea','compose-input');input.setAttribute('aria-label','Compose message');input.placeholder='Write a message or queue a note…';card.appendChild(input);
    var actions=make('div','compose-actions'),send=make('button',null,'Send when ready'),queue=make('button',null,'Queue for idle');
    send.type=queue.type='button';actions.appendChild(send);actions.appendChild(queue);card.appendChild(actions);
    var choices=make('div','compose-draft-actions');choices.hidden=true;
    var queueInstead=make('button',null,'Queue instead'),sendAnyway=make('button',null,'Send anyway (appends)');
    queueInstead.type=sendAnyway.type='button';choices.appendChild(queueInstead);choices.appendChild(sendAnyway);card.appendChild(choices);
    var status=make('div','compose-status');status.setAttribute('aria-live','polite');card.appendChild(status);
    var notes=make('div','compose-notes');card.appendChild(notes);host.appendChild(card);
    if(window.attachPromptComplete)window.attachPromptComplete(input);
    ['keydown','keyup','keypress'].forEach(function(name){card.addEventListener(name,function(e){e.stopPropagation();});});
    function setPending(value){pending=value;send.disabled=queue.disabled=queueInstead.disabled=sendAnyway.disabled=value;}
    function stillOwned(){
      if(closed)return false;
      if(window.ExtVT&&typeof window.ExtVT.ttySession==='function'&&window.ExtVT.ttySession(tid)===sid)return true;
      status.textContent='The terminal session changed; reopen Compose.';return false;
    }
    function dismiss(){closed=true;if(host._composeClose===dismiss)delete host._composeClose;card.remove();}
    host._composeClose=dismiss;
    close.addEventListener('click',dismiss);
    async function json(url,body){
      var response=await fetch(url,body==null?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      var data=await response.json();if(!response.ok)throw new Error(data.error||'Request failed');return data;
    }
    function renderNotes(d){
      notes.textContent='';var all=(d.notes||[]).filter(function(n){return !n.scope||n.scope==='session';});
      all.forEach(function(n,i){
        if(!n.pushed)return;
        var row=make('div','compose-note'),label=make('span',null,n.text),typing=d.note_queue&&d.note_queue.typing===n.id;
        row.appendChild(label);
        [['Cancel','/api/notes/push',{id:n.id,pushed:true}],['Earlier','/api/notes/move',{id:n.id,to:i-1}],
         ['Later','/api/notes/move',{id:n.id,to:i+1}],['Send now','/api/notes/send-now',{id:n.id}]].forEach(function(spec,k){
          var button=make('button',null,spec[0]);button.type='button';button.disabled=!!typing||(k===1&&i===0)||(k===2&&i===all.length-1);
          if(typing)button.title='being typed';button.addEventListener('click',async function(){
            if(pending||!stillOwned())return;setPending(true);try{await json(spec[1],Object.assign({session:sid},spec[2]));await refresh();}catch(e){status.textContent=e.message;}finally{setPending(false);}
          });row.appendChild(button);
        });notes.appendChild(row);
      });
    }
    async function refresh(){
      try{var d=await json('/api/session?id='+encodeURIComponent(sid));if(closed)return;session=d;
        send.textContent=d.term_attached&&d.term_tty===tid?'Send now':'Send when ready';renderNotes(d);
      }catch(e){if(!closed){session=null;send.textContent='Send when ready';status.textContent=e.message;}}
    }
    async function queueText(){
      var text=input.value;if(!text.trim()||pending||!stillOwned())return;setPending(true);
      try{await json('/api/notes',{session:sid,text:text,pushed:true});if(closed)return;
        if(input.value===text)input.value='';choices.hidden=true;status.textContent='Note queued.';await refresh();
      }catch(e){if(!closed)status.textContent=e.message;}finally{setPending(false);}
    }
    async function sendText(force){
      var text=input.value;if(!text.trim()||pending||!stillOwned())return;
      if(!force&&(!session||!session.term_attached||session.term_tty!==tid))return queueText();
      setPending(true);
      try{var result=await json('/api/term/inject',{session:sid,tty:tid,text:text,submit:true,clear_first:false,require_claude:true,guard_draft:!force});
        if(closed)return;
        if(result.draft!=null){choices.hidden=false;status.textContent='A draft is already in this terminal. Queue instead or append explicitly.';return;}
        if(!result.ok){choices.hidden=true;status.textContent=result.reason||'Could not send.';return;}
        choices.hidden=true;if(result.submitted){if(input.value===text)input.value='';status.textContent='Sent.';}
        else status.textContent='Sent; submission not confirmed.';
      }catch(e){if(!closed)status.textContent=e.message;}finally{setPending(false);}
    }
    send.addEventListener('click',function(){return sendText(false);});queue.addEventListener('click',function(){return queueText();});
    queueInstead.addEventListener('click',function(){return queueText();});sendAnyway.addEventListener('click',function(){return sendText(true);});
    var ready=refresh();return {element:card,input:input,send:send,queue:queue,ready:ready,close:dismiss};
  }
  window.ComposeCard={open:open};
})();
