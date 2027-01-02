// What is StallMate's own in the admin page that all our apps share (pages/look/console.js, the same file as in Document Register).
Console({
  id: 'stallmate', name: 'StallMate', path: 'shops', freeDays: 15,
  plans: { starter: { name: 'Starter', price: 299, says: 'up to 2 cashiers' }, growth: { name: 'Growth', price: 599, says: 'up to 5 cashiers' }, business: { name: 'Business', price: 999, says: 'up to 15 cashiers' }, custom: { name: 'Custom' } },
  list: answer => answer,
  company: c => ({
    active: c.lastSale, using: [`${c.cashiers}${c.limit ? ` of ${c.limit}` : ''} ${c.cashiers === 1 && !c.limit ? 'cashier' : 'cashiers'}`, c.lastSale ? `Last sale ${Look.date(c.lastSale)}` : 'No sale yet'],
    usage: [[c.cashiers, c.limit ? `Cashiers, of ${c.limit}` : 'Cashiers'], [c.lastSale ? Look.date(c.lastSale) : 'None yet', 'Last sale']],
    limits: [['Cashiers', c.limit ? `Up to ${c.limit}` : 'Not limited in the free trial']],
  }),
  paused: 'Cashiers can no longer bill. The owner can still see past sales.',
  custom: c => [['cashiers', 'Cashiers', { min: 1, max: 1000, value: c.plan === 'custom' ? c.limit : '' }], ['price', 'Price a month in ₹, before GST', { min: 0, step: '0.01', value: c.plan === 'custom' && c.price ? c.price / 100 : '' }]],
  customSent: v => ({ cashiers: Number(v.cashiers), price: v.price === '' ? null : Math.round(Number(v.price) * 100) }),
  more: [['New password link', 'key', (c, act) => Look.ask({ name: `New password link for ${c.name}`, save: 'Make link', text: `The owner opens the link and chooses a new password. It works once, for 24 hours.${c.email ? ` Send it only to ${c.email} or ${c.phone}.` : ''}`, go: async () => {
    const { path } = await act('password-link'), link = location.origin.replace('-admin.', '.') + path;   // the shops' address is this one without "-admin"
    setTimeout(() => Look.ask({ name: 'Copy this link', text: 'It is shown only once.', save: 'Copy', kids: [Look.field('Link', 'link', 'text', { value: link, readonly: true })], go: async () => { await navigator.clipboard.writeText(link); Look.say('Copied.'); } }));
  } })]],
});
