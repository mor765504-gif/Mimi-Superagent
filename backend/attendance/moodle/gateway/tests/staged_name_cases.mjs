// Synthetic filenames shared by the Node and Python boundary regressions.
export const stagedNameCases = [
  {name:'synthetic.pdf', suffix:'synthetic.pdf'},
  {name:'Synthetic Assessment 2 revised v6.pdf', suffix:'Synthetic_Assessment_2_revised_v6.pdf'},
  {name:'Synthetic \t  brief.pdf', suffix:'Synthetic_brief.pdf', rejected:true},
  {name:'合成课程资料.pdf', suffix:'_.pdf'},
  {name:'Synthetic (revision 2) #3.pdf', suffix:'Synthetic_revision_2_3.pdf'},
  {name:'Synthetic   __brief.pdf', suffix:'Synthetic_brief.pdf'},
  {name:'Synthetic..revision...pdf', suffix:'Synthetic.revision.pdf'},
  {name:'s'.repeat(190)+'.pdf'},
  {name:'s'.repeat(236)+'.pdf'},
  {name:'Synthetic brief.', suffix:'Synthetic_brief'},
  {name:'s'.repeat(236)+'.'},
  {name:'Synthetic..', suffix:'Synthetic'},
  {name:'Synthetic # notes.TXT', suffix:'Synthetic_notes.TXT', mime:'text/plain'},
];
