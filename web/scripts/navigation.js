document.querySelectorAll('[data-view]').forEach(tab => tab.onclick = () => {
  const enteringMacros=tab.dataset.view==='macros' && $('macros').hidden;
  document.querySelectorAll('[data-view]').forEach(item => item.setAttribute('aria-pressed', item===tab));
  document.querySelectorAll('main > section').forEach(view => view.hidden = view.id!==tab.dataset.view && !(tab.dataset.view==='setup' && view.id==='api'));
  show('');
  if(enteringMacros) document.querySelectorAll('#macros .macro-settings > details').forEach(detail=>detail.open=false);
  if(tab.dataset.view==='macros') openDefaultMacro();
  if(tab.dataset.view==='macros') void refreshMacroHistory();
  if(tab.dataset.view==='log') void refreshLog();
});
