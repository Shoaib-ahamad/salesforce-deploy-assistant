trigger AccountTrigger on Account (after update) {
    AccountService.handleAfterUpdate(Trigger.new);
}
