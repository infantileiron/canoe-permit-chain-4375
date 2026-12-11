PROFILE = {'title':'芦荡桨友站·静水独木舟领证问路','direction':'分段管辖权限的多轮引证及许可证修订失效',
           'object':'静水独木舟出行组的领证咨询与辖区公告','outcome':'含分段适用条件、禁止原因和公开办理出处的咨询答复',
           'summary':'芦荡的 5 位接待队员在小团领证前逐轮核对落水点、时段和船只数。自然保护处保留按组签发的代办说明，申请人只能看到自己获授权的渠道。',
           'workflow':['08:30 接收闸南落水点的普通访问。','08:35 顾客补充为三船和午前出发。','08:40 核对本团代办出处。',
                       '09:10 区段午前维护发出新版公告。','09:15 缓存里原段规则不再作为领证凭据。','09:20 从公众候补落水点重新发起咨询。']}
POLICY = {'places': {'闸南':'south-gate','南口':'south-gate','south-gate':'south-gate','湾口':'bay'},
          'group_limit':12,'max_age':14}
OTHER_POLICY = dict(POLICY,max_age=10)
RECORDS = [
    {'id':'AUTH-R','kind':'authority','zone':'south-gate','group':'trail-team','members':['demo-viewer'],'from_day':5,'until_day':40},
    {'id':'CP-TEAM','kind':'permit','zone':'south-gate','title':'有干线授权的无声桨团领证','tags':['领证','闸南'],
     'role':'trail-team','revision':4,'days':[5,40],'hours':[[490,710]],'craft':5,'clause':'清水团发-4.1','desk':'南闸联络棚','priority':30},
    {'id':'CP-PUBLIC','kind':'permit','zone':'south-gate','title':'闸南普通领证渠道','tags':['领证','闸南'],
     'role':'public','revision':2,'days':[5,45],'hours':[[520,700]],'craft':3,'clause':'静河通行-2.3','desk':'闸下公众值班室','priority':20},
    {'id':'CP-BAY','kind':'permit','zone':'bay','title':'湾口公众领证渠道','tags':['领证','湾口'],
     'role':'public','revision':1,'days':[5,40],'hours':[[560,850]],'craft':2,'clause':'湾口接待-1.3','desk':'芦棚站','priority':20},
    {'id':'THREAD-11','kind':'thread','owner':'demo-viewer','revision':2,'last_day':17,
     'slots':{'zone':'south-gate','group':'trail-team','craft':3},'evidence':{'CP-TEAM':4}},
]
Q = {'text':'领证','thread':'THREAD-11','day':18,'minute':590}
DEMOS = [(Q,'CP-TEAM'), ({'text':'湾口','day':18,'minute':595,'craft':2},'CP-BAY'),
         (dict(Q,minute=710),None), ({'text':'领证','day':18},None)]
COMMANDS = {'capture_turn':'保存本轮已核验槽位及可引用文书版本。',
            'replace_permit':'用管理站新时段公告替换当前规则并标出旧咨询出处。'}
VIEWER_COMMANDS = {'capture_turn'}
PUBLISHER_COMMANDS = {'replace_permit'}
